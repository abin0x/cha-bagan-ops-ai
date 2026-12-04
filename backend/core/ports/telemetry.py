from __future__ import annotations

from typing import Mapping, Optional, Protocol, Sequence

from core.domain.dataset import DatasetInfo, ServiceEntry
from core.domain.telemetry import LogLine, MetricSeries, RequestObservation, Span, TimeWindow


class MetricsQuery(Protocol):
    def datasets(self) -> Sequence[str]:
        """Ids of the bodies of telemetry this source can answer for."""
        ...

    def describe(self, dataset_id: str) -> DatasetInfo:
        """The span the telemetry covers and, when the source states one, its decision time."""
        ...

    def services(self, dataset_id: str) -> Sequence[ServiceEntry]:
        """The service directory for this telemetry: owner and edge-path membership."""
        ...

    def all_series(self, dataset_id: str, window: TimeWindow) -> Sequence[MetricSeries]:
        """Every metric series in the window, whatever its name."""
        ...

    def requests(self, dataset_id: str, window: TimeWindow) -> Sequence[RequestObservation]:
        """Per-request observations in the window; empty when the source only has series."""
        ...

    def series(
        self, dataset_id: str, name: str, window: TimeWindow, matchers: Optional[Mapping[str, str]] = None
    ) -> Sequence[MetricSeries]:
        """Series with this name whose labels equal every matcher. Missing series are not an error."""
        ...


class LogQuery(Protocol):
    def logs(
        self, dataset_id: str, window: TimeWindow, service: Optional[str] = None, trace_id: Optional[str] = None
    ) -> Sequence[LogLine]:
        ...


class TraceQuery(Protocol):
    def spans(self, dataset_id: str, window: TimeWindow, trace_id: Optional[str] = None) -> Sequence[Span]:
        ...
