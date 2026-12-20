"""Replay the one bundled coupon failure against bounded external history."""

import ast
import inspect
import json
import textwrap
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from uuid import UUID

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .events import Event
from .replay_result import CouponState, ReplayResult

RELEASE = "a" * 40
WINDOW = timedelta(seconds=60)


def quote(amount: int, coupon: str | None) -> int:
    """Buggy deployed example: explicit null reaches a string operation."""
    if coupon is None:
        return coupon.strip() and amount  # type: ignore[union-attr]
    return amount - (amount // 10 if coupon == "SAVE10" else 0)


def _target_line() -> int | None:
    """Find the coupon string operation line from source metadata, without execution."""
    try:
        source, first_line = inspect.getsourcelines(quote)
        module = ast.parse(textwrap.dedent("".join(source)))
    except (OSError, SyntaxError, TypeError):
        return None
    target_lines = {
        node.lineno
        for node in ast.walk(module)
        if isinstance(node, ast.Attribute)
        and node.attr == "strip"
        and isinstance(node.value, ast.Name)
        and node.value.id == "coupon"
    }
    if len(target_lines) != 1:
        return None
    return first_line + next(iter(target_lines)) - 1


TARGET_LINE = _target_line()


def is_replay_target(event: Event) -> bool:
    """Whether an occurrence identifies the one bundled, allowlisted failure."""
    return (
        event.environment == "demo"
        and event.release == RELEASE
        and TARGET_LINE is not None
        and (event.error_type, event.filename, event.function, event.line)
        == ("AttributeError", "replay.py", "quote", TARGET_LINE)
    )


def _app() -> FastAPI:
    app = FastAPI()

    @app.exception_handler(AttributeError)
    async def quote_error(_request: Request, error: AttributeError) -> JSONResponse:
        traceback = error.__traceback__
        while traceback is not None and traceback.tb_frame.f_code.co_name != "quote":
            traceback = traceback.tb_next
        if traceback is None:
            return JSONResponse({"error": "AttributeError"}, status_code=500)
        code = traceback.tb_frame.f_code
        return JSONResponse(
            {
                "error": "AttributeError",
                "filename": Path(code.co_filename).name,
                "function": code.co_name,
                "line": traceback.tb_lineno,
            },
            status_code=500,
        )

    @app.post("/quote")
    async def handle_quote(body: dict[str, object]) -> JSONResponse:
        amount = body.get("amount", 0)
        # Omission is the working control case; explicit null must still fail.
        coupon = body.get("coupon", "")
        total = quote(int(cast(str | int, amount)), cast(str | None, coupon))
        return JSONResponse({"amount": total})

    return app


def _history(path: Path) -> list[dict[str, object]] | None:
    rows: list[dict[str, object]] = []
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                item = cast(object, json.loads(line))
                if not isinstance(item, dict):
                    return None
                rows.append(cast(dict[str, object], item))
    except OSError:
        raise
    except (UnicodeError, json.JSONDecodeError, ValueError):
        return None
    return rows


def prepare_replay(
    event: Event,
    organization_id: UUID,
    project_id: UUID,
    history: Path,
    *,
    allow_real_release: bool = False,
) -> ReplayResult | int:
    """Validate bounded evidence, returning only the sanitized expected failure line."""
    if event.environment != "demo" or (event.release != RELEASE and not allow_real_release):
        return ReplayResult("unverified", "unsupported_target")
    if (event.error_type, event.filename, event.function) != (
        "AttributeError",
        "replay.py",
        "quote",
    ):
        return ReplayResult("unverified", "failure_mismatch")
    try:
        rows = _history(history)
    except OSError:
        return ReplayResult("unknown", "unavailable")
    if rows is None:
        return ReplayResult("unknown", "invalid_history")

    matches: list[dict[str, object]] = []
    event_time = event.occurred_at.astimezone(UTC)
    for row in rows:
        try:
            raw_time = row["occurred_at"]
            if not isinstance(raw_time, str):
                return ReplayResult("unknown", "invalid_history")
            parsed_time = datetime.fromisoformat(raw_time)
            if parsed_time.tzinfo is None:
                return ReplayResult("unknown", "invalid_history")
            row_time = parsed_time.astimezone(UTC)
        except (KeyError, TypeError, ValueError, OverflowError):
            return ReplayResult("unknown", "invalid_history")
        if (
            row.get("organization_id") == str(organization_id)
            and row.get("project_id") == str(project_id)
            and row.get("environment") == event.environment
            and row.get("trace_id") == event.trace_id
            and row.get("method") == "POST"
            and row.get("route") == "/quote"
            and abs(row_time - event_time) <= WINDOW
        ):
            matches.append(row)
    if not matches:
        return ReplayResult("unverified", "not_found")
    if len(matches) != 1:
        return ReplayResult("unverified", "ambiguous")
    raw_state = matches[0].get("coupon_state")
    if not isinstance(raw_state, str) or raw_state not in {"missing", "explicit_null", "value"}:
        return ReplayResult("unverified", "invalid_state")
    state = cast(CouponState, raw_state)
    if state != "explicit_null":
        return ReplayResult("unverified", "invalid_state", coupon_state=state)

    return event.line


def prepare_deployed_replay(
    event: Event, organization_id: UUID, project_id: UUID, history: Path
) -> ReplayResult | int:
    """Validate matched history before allowing an operator-confirmed real release."""
    return prepare_replay(event, organization_id, project_id, history, allow_real_release=True)


async def replay(
    event: Event, organization_id: UUID, project_id: UUID, history: Path
) -> ReplayResult:
    """Compatibility wrapper: validate history and replay only the bundled app."""
    prepared = prepare_replay(event, organization_id, project_id, history)
    if isinstance(prepared, ReplayResult):
        return prepared
    return await execute_replay(prepared)


async def execute_replay(line: int) -> ReplayResult:
    """Run one fixed failure and control request against the bundled app."""
    try:
        transport = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://tracefix.local"
        ) as client:
            failed = await client.post("/quote", json={"amount": 10000, "coupon": None})
            control = await client.post("/quote", json={"amount": 10000})
    except Exception:  # noqa: BLE001 - local runtime failures are sanitized environment errors.
        return ReplayResult("unknown", "replay_error", coupon_state="explicit_null")
    try:
        observed = failed.json()
    except (ValueError, UnicodeError):
        return ReplayResult(
            "unverified",
            "failure_mismatch",
            coupon_state="explicit_null",
            failure_status=failed.status_code,
        )
    if not isinstance(observed, dict):
        return ReplayResult(
            "unverified",
            "failure_mismatch",
            coupon_state="explicit_null",
            failure_status=failed.status_code,
        )
    observed = cast(dict[str, object], observed)
    if failed.status_code != 500 or (
        observed.get("error"),
        observed.get("filename"),
        observed.get("function"),
        observed.get("line"),
    ) != ("AttributeError", "replay.py", "quote", line):
        return ReplayResult(
            "unverified",
            "failure_mismatch",
            coupon_state="explicit_null",
            failure_status=failed.status_code,
        )
    try:
        control_body = control.json()
    except (ValueError, UnicodeError):
        control_body = {}
    if not isinstance(control_body, dict):
        control_body = {}
    control_body = cast(dict[str, object], control_body)
    amount: object = control_body.get("amount")
    if control.status_code != 200 or type(amount) is not int or amount != 10000:
        return ReplayResult(
            "unverified",
            "control_mismatch",
            coupon_state="explicit_null",
            failure_status=failed.status_code,
            control_status=control.status_code,
            control_amount=amount if type(amount) is int else None,
        )
    return ReplayResult("reproduced", "matched", "explicit_null", 500, 200, 10000)
