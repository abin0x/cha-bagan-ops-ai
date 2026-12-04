from __future__ import annotations

from datetime import datetime
from typing import Protocol


class Clock(Protocol):
    """The only source of "now" for the core. Decisions never read the wall clock directly:
    with replayed telemetry "now" is the replay position, not the time on the laptop."""

    def now(self) -> datetime:
        """A timezone-aware moment."""
        ...
