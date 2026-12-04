from __future__ import annotations

from datetime import datetime, timedelta, timezone

from core.domain.events import require_aware


class SystemClock:
    """Wall-clock time in UTC. For live telemetry only."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FixtureClock:
    """A clock that stands where it is put. A replay moves it forward through the telemetry,
    so the age of a change is measured against the data, not against the laptop."""

    def __init__(self, at: datetime) -> None:
        self._now = require_aware(at, "at")

    def now(self) -> datetime:
        return self._now

    def set(self, at: datetime) -> None:
        self._now = require_aware(at, "at")

    def advance(self, step: timedelta) -> datetime:
        if step < timedelta(0):
            raise ValueError("a clock does not go backwards")
        self._now = self._now + step
        return self._now
