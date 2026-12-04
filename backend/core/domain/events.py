"""Domain events: the only record of what happened to an incident, plan or action."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping


def require_aware(value: datetime, name: str) -> datetime:
    """Reject naive timestamps: every time in the core carries an explicit offset."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value


@dataclass(frozen=True)
class NewEvent:
    """An event that has not been stored yet."""

    type: str
    actor: str
    occurred_at: datetime
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.type:
            raise ValueError("event type is required")
        if not self.actor:
            raise ValueError("event actor is required")
        require_aware(self.occurred_at, "occurred_at")


@dataclass(frozen=True)
class StoredEvent:
    """An event as read back from a stream. `version` starts at 1 and has no gaps."""

    stream_id: str
    version: int
    type: str
    actor: str
    occurred_at: datetime
    payload: Mapping[str, Any]
