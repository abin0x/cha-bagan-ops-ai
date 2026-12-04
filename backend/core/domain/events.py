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


@dataclass(frozen=True)
class Actor:
    """Who did something: a kind (a human role, "agent" or "platform") and an id."""

    kind: str
    id: str

    def __post_init__(self) -> None:
        if not self.kind or not self.id:
            raise ValueError("an actor needs a kind and an id")


def _check_lifecycle_event(event: Any) -> None:
    if not event.incident_id:
        raise ValueError("incident id is required")
    if isinstance(event.sequence, bool) or not isinstance(event.sequence, int) or event.sequence < 1:
        raise ValueError("sequence must be a whole number from 1")
    if not isinstance(event.actor, Actor):
        raise ValueError("actor must be an Actor")
    require_aware(event.occurred_at, "occurred_at")


@dataclass(frozen=True)
class IncidentOpened:
    """The first event of an incident. It fixes how many failed verifications may return
    to planning, so the same events always rebuild the same incident."""

    incident_id: str
    sequence: int
    status: str
    actor: Actor
    occurred_at: datetime
    max_verification_retries: int
    reason: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check_lifecycle_event(self)
        bound = self.max_verification_retries
        if isinstance(bound, bool) or not isinstance(bound, int) or bound < 0:
            raise ValueError("max_verification_retries must be a whole number from 0")


@dataclass(frozen=True)
class IncidentTransitioned:
    """One accepted move of an incident. Statuses and trigger are plain strings."""

    incident_id: str
    sequence: int
    from_status: str
    to_status: str
    trigger: str
    actor: Actor
    occurred_at: datetime
    reason: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check_lifecycle_event(self)
        if not self.from_status or not self.to_status or not self.trigger:
            raise ValueError("a transition names its trigger and both statuses")
