"""Telemetry records as the core sees them, after translation at the adapter boundary.

Every record carries `dataset_id`: record ids such as CFG-014 or REQ-00001 repeat
across datasets, so an id is only unique together with its dataset.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Optional, Sequence, Tuple

from core.domain.events import require_aware


@dataclass(frozen=True)
class TimeWindow:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        require_aware(self.start, "start")
        require_aware(self.end, "end")
        if self.end < self.start:
            raise ValueError("window end is before its start")

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment < self.end


@dataclass(frozen=True)
class RequestObservation:
    dataset_id: str
    id: str
    timestamp: datetime
    route: str
    service: str
    outcome: str
    attempt_number: int
    is_canary: bool
    mesh_rejected: bool
    latency_ms: Optional[float]


@dataclass(frozen=True)
class MetricSeries:
    """A named series. `points` are (time, value); a value of None is a missing sample."""

    dataset_id: str
    id: str
    name: str
    labels: Mapping[str, str]
    kind: str  # "counter", "gauge" or "window_total"
    points: Sequence[Tuple[datetime, Optional[float]]]


@dataclass(frozen=True)
class LogLine:
    dataset_id: str
    id: str
    timestamp: datetime
    service: str
    level: str
    message: str
    trace_id: Optional[str]
    attributes: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Span:
    dataset_id: str
    id: str
    trace_id: str
    span_id: str
    parent_span_id: Optional[str]
    service: str
    kind: str
    status: str
    attributes: Mapping[str, Any] = field(default_factory=dict)
    start: Optional[datetime] = None
    duration_ms: Optional[float] = None


@dataclass(frozen=True)
class ChangeEvent:
    """One change from Git, a GitOps controller, the Kubernetes audit log or a flag provider."""

    dataset_id: str
    id: str
    source: str
    at: Optional[datetime]  # None: the source gave this change no time
    attributes: Mapping[str, Any] = field(default_factory=dict)
