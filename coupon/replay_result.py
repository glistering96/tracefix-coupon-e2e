"""Safe, bounded result metadata for an isolated replay."""

import re
from dataclasses import dataclass
from typing import Literal, cast

ReplayOutcome = Literal["reproduced", "unverified", "unknown"]
ReplayReason = Literal[
    "matched",
    "unsupported_target",
    "not_found",
    "ambiguous",
    "invalid_state",
    "unavailable",
    "invalid_history",
    "failure_mismatch",
    "control_mismatch",
    "replay_error",
    "deployed_executor_unavailable",
    "image_unverified",
    "image_mismatch",
]
CouponState = Literal["missing", "explicit_null", "value"]
ExecutionTarget = Literal["deployed"]


@dataclass(frozen=True)
class ReplayResult:
    outcome: ReplayOutcome
    reason: ReplayReason
    coupon_state: CouponState | None = None
    failure_status: int | None = None
    control_status: int | None = None
    control_amount: int | None = None
    execution_target: ExecutionTarget | None = None
    release_sha: str | None = None
    image_digest: str | None = None

    @classmethod
    def from_dict(cls, value: object) -> "ReplayResult":
        """Parse the public result shape while rejecting unknown or unsafe fields."""
        allowed = {
            "outcome",
            "reason",
            "coupon_state",
            "failure_status",
            "control_status",
            "control_amount",
            "execution_target",
            "release_sha",
            "image_digest",
        }
        if not isinstance(value, dict):
            raise ValueError("Invalid replay result")  # noqa: TRY004
        data = cast(dict[str, object], value)
        if set(data) - allowed:
            raise ValueError("Invalid replay result")
        if "outcome" not in data or "reason" not in data:
            raise ValueError("Invalid replay result")
        if any(key in data and type(data[key]) is not str for key in ("outcome", "reason")):
            raise ValueError("Invalid replay result")
        for key in ("failure_status", "control_status", "control_amount"):
            if key in data and data[key] is not None and type(data[key]) is not int:
                raise ValueError("Invalid replay result")
        if (
            "coupon_state" in data
            and data["coupon_state"] is not None
            and type(data["coupon_state"]) is not str
        ):
            raise ValueError("Invalid replay result")
        for key in ("execution_target", "release_sha", "image_digest"):
            if key in data and data[key] is not None and type(data[key]) is not str:
                raise ValueError("Invalid replay result")
        result = cls(
            outcome=cast(ReplayOutcome, data["outcome"]),
            reason=cast(ReplayReason, data["reason"]),
            coupon_state=cast(CouponState | None, data.get("coupon_state")),
            failure_status=cast(int | None, data.get("failure_status")),
            control_status=cast(int | None, data.get("control_status")),
            control_amount=cast(int | None, data.get("control_amount")),
            execution_target=cast(ExecutionTarget | None, data.get("execution_target")),
            release_sha=cast(str | None, data.get("release_sha")),
            image_digest=cast(str | None, data.get("image_digest")),
        )
        result.validate()
        return result

    def validate(self) -> None:
        """Reject values that cannot safely represent a bounded replay result."""
        numeric_fields = (self.failure_status, self.control_status, self.control_amount)
        expected_outcomes = {
            "matched": "reproduced",
            "unsupported_target": "unverified",
            "not_found": "unverified",
            "ambiguous": "unverified",
            "invalid_state": "unverified",
            "unavailable": "unknown",
            "invalid_history": "unknown",
            "failure_mismatch": "unverified",
            "control_mismatch": "unverified",
            "replay_error": "unknown",
            "deployed_executor_unavailable": "unknown",
            "image_unverified": "unknown",
            "image_mismatch": "unknown",
        }
        if (
            type(self) is not ReplayResult
            or self.outcome not in {"reproduced", "unverified", "unknown"}
            or self.reason
            not in {
                "matched",
                "unsupported_target",
                "not_found",
                "ambiguous",
                "invalid_state",
                "unavailable",
                "invalid_history",
                "failure_mismatch",
                "control_mismatch",
                "replay_error",
                "deployed_executor_unavailable",
                "image_unverified",
                "image_mismatch",
            }
            or self.coupon_state not in {None, "missing", "explicit_null", "value"}
            or any(value is not None and type(value) is not int for value in numeric_fields)
            or any(
                value is not None and not 100 <= value <= 599
                for value in (self.failure_status, self.control_status)
            )
            or (self.control_amount is not None and not 0 <= self.control_amount <= 1_000_000_000)
            or self.outcome != expected_outcomes.get(self.reason)
            or (
                any(
                    value is not None
                    for value in (self.execution_target, self.release_sha, self.image_digest)
                )
                and (
                    self.execution_target != "deployed"
                    or self.release_sha is None
                    or re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", self.release_sha) is None
                    or self.image_digest is None
                    or re.fullmatch(r"sha256:[a-f0-9]{64}", self.image_digest) is None
                )
            )
            or (
                self.reason
                in {"deployed_executor_unavailable", "image_unverified", "image_mismatch"}
                and (
                    self.coupon_state is not None
                    or any(value is not None for value in numeric_fields)
                )
            )
            or (
                self.reason == "matched"
                and (
                    self.coupon_state != "explicit_null"
                    or self.failure_status != 500
                    or self.control_status != 200
                    or self.control_amount != 10000
                )
            )
            or (self.reason == "invalid_state" and self.coupon_state == "explicit_null")
            or (
                self.reason == "invalid_state"
                and any(value is not None for value in numeric_fields)
            )
            or (
                self.reason
                in {
                    "unsupported_target",
                    "not_found",
                    "ambiguous",
                    "unavailable",
                    "invalid_history",
                }
                and any(value is not None for value in numeric_fields + (self.coupon_state,))
            )
            or (
                self.reason == "failure_mismatch"
                and (
                    not (
                        self.coupon_state is None and all(value is None for value in numeric_fields)
                    )
                    and not (
                        self.coupon_state == "explicit_null"
                        and self.failure_status is not None
                        and self.control_status is None
                        and self.control_amount is None
                    )
                )
            )
            or (
                self.reason == "control_mismatch"
                and (
                    self.coupon_state != "explicit_null"
                    or self.failure_status != 500
                    or self.control_status is None
                    or (self.control_status == 200 and self.control_amount == 10000)
                )
            )
            or (
                self.reason == "replay_error"
                and (
                    self.coupon_state not in {None, "explicit_null"}
                    or self.failure_status is not None
                    or self.control_status is not None
                    or self.control_amount is not None
                )
            )
        ):
            raise ValueError("Invalid replay result")
