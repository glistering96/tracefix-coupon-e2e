"""Input contract and stable identity of an occurrence."""

from hashlib import sha256
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class Event(BaseModel):
    """Allow only the metadata needed to group and correlate failures."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    event_id: UUID
    occurred_at: AwareDatetime
    trace_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    environment: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,64}$")
    release: str = Field(pattern=r"^([a-f0-9]{40}|[a-f0-9]{64})$")
    error_type: str = Field(pattern=r"^[\w.$]+$", max_length=160)
    filename: str = Field(pattern=r"^[\w. -]+$", max_length=255)
    function: str = Field(pattern=r"^[\w.<>$-]+$", max_length=160)
    line: int = Field(ge=1, le=2147483647)

    @property
    def fingerprint(self) -> str:
        """Group the same error at the same source location."""
        identity = f"{self.error_type}:{self.filename}:{self.function}:{self.line}"
        return sha256(identity.encode()).hexdigest()
