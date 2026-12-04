"""What the core needs to know about a body of telemetry before deciding on it."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from core.domain.events import require_aware
from core.domain.telemetry import TimeWindow


@dataclass(frozen=True)
class DatasetInfo:
    """`window` is the span the telemetry covers. `declared_decision_time` is set only
    when the source states the moment a decision is being made."""

    dataset_id: str
    window: TimeWindow
    declared_decision_time: Optional[datetime] = None

    def __post_init__(self) -> None:
        if self.declared_decision_time is not None:
            require_aware(self.declared_decision_time, "declared_decision_time")

    @property
    def decision_time(self) -> datetime:
        """The moment decisions are made for this telemetry: the declared one, else the
        end of the window. Never the wall clock."""
        return self.declared_decision_time or self.window.end


@dataclass(frozen=True)
class ServiceEntry:
    """One line of the service directory, as the telemetry source declares it."""

    id: str
    owner: str
    edge_path: bool
