"""Route each dataset to its configured reader, including optional live telemetry."""
from __future__ import annotations

from typing import Any, List, Mapping, Optional, Sequence

from adapters.fixtures.part1 import UnknownDataset
from core.domain.dataset import DatasetInfo, ServiceEntry
from core.domain.telemetry import ChangeEvent, LogLine, MetricSeries, RequestObservation, Span, TimeWindow


class FixtureCatalog:
    def __init__(self, readers: Sequence[Any]) -> None:
        self.readers = list(readers)

    def datasets(self) -> Sequence[str]:
        found: List[str] = []
        for reader in self.readers:
            found.extend(item for item in reader.datasets() if item not in found)
        return found

    def _reader(self, dataset_id: str):
        for reader in self.readers:
            # A file reader looks on disk again before it calls a name unknown.
            has = getattr(reader, "has", None)
            if has(dataset_id) if has else dataset_id in reader.datasets():
                return reader
        raise UnknownDataset(dataset_id)

    def describe(self, dataset_id: str) -> DatasetInfo:
        return self._reader(dataset_id).describe(dataset_id)

    def services(self, dataset_id: str) -> Sequence[ServiceEntry]:
        return self._reader(dataset_id).services(dataset_id)

    def requests(self, dataset_id: str, window: TimeWindow) -> Sequence[RequestObservation]:
        return self._reader(dataset_id).requests(dataset_id, window)

    def all_series(self, dataset_id: str, window: TimeWindow) -> Sequence[MetricSeries]:
        return self._reader(dataset_id).all_series(dataset_id, window)

    def series(
        self, dataset_id: str, name: str, window: TimeWindow, matchers: Optional[Mapping[str, str]] = None
    ) -> Sequence[MetricSeries]:
        return self._reader(dataset_id).series(dataset_id, name, window, matchers)

    def logs(
        self, dataset_id: str, window: TimeWindow, service: Optional[str] = None, trace_id: Optional[str] = None
    ) -> Sequence[LogLine]:
        return self._reader(dataset_id).logs(dataset_id, window, service, trace_id)

    def spans(self, dataset_id: str, window: TimeWindow, trace_id: Optional[str] = None) -> Sequence[Span]:
        return self._reader(dataset_id).spans(dataset_id, window, trace_id)

    def changes(self, dataset_id: str, window: TimeWindow) -> Sequence[ChangeEvent]:
        return self._reader(dataset_id).changes(dataset_id, window)

    def sources_searched(self, dataset_id: str) -> Sequence[str]:
        return self._reader(dataset_id).sources_searched(dataset_id)

    def environment(self, dataset_id: str) -> Mapping[str, Any]:
        return self._reader(dataset_id).environment(dataset_id)
