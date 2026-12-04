"""Reads the compact fixture files and translates them into the core's records.

Datasets are found by listing the directory. The fixture index and the commentary keys
inside each file describe the intended answer, so they are discarded here, at the
boundary, before anything else can see them.

The directory may change while the platform runs: a file that is added, rewritten or
removed is seen at the next look (see files.py), and nothing parsed from an earlier
version of a file is served after it.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from adapters.fixtures.files import Pace, Signature, UnknownDataset, UnreadableDataset, read_object, signature
from core.domain.dataset import DatasetInfo, ServiceEntry
from core.domain.telemetry import ChangeEvent, LogLine, MetricSeries, RequestObservation, Span, TimeWindow

# Commentary written for a human reader of the fixture. Never evidence.
COMMENTARY_KEYS = frozenset({"errata", "corrections", "reading", "title", "scenario"})
SUFFIX = ".compact.json"
LOG_FIELDS = frozenset({"id", "timestamp", "service", "level", "message", "trace_id"})
TIME_FIELDS = ("committed_at", "merged_at", "synced_at")
# What a recorded platform action is: the act, not the remark attached to it for the reader.
ATTEMPT_FIELDS = frozenset({"action", "target", "applied_value"})
NOT_ENVIRONMENT = frozenset({"remediation_attempt", "decision_time"})


__all__ = ["Part1Fixtures", "UnknownDataset", "UnreadableDataset", "parse_time", "time_or_none"]
LISTING = object()


def parse_time(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    if moment.utcoffset() is None:
        raise ValueError(f"timestamp without an offset: {raw!r}")
    return moment


def time_or_none(raw: Any) -> Optional[datetime]:
    """A recorded moment, or None when the record has none that can be placed on the
    timeline: missing, not a timestamp, or without an offset (which could be any zone)."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return parse_time(raw.strip())
    except ValueError:
        return None


class Part1Fixtures:
    """`root` holds one set of files directly and may hold further sets in sub-directories.
    A dataset id is `<set>/<file stem>`; the set of the files directly under root is `original`."""

    def __init__(self, root: Path, recheck_seconds: float = 1.0, now: Callable[[], float] = time.monotonic) -> None:
        self.root = Path(root)
        self._pace = Pace(recheck_seconds, now)
        self._listing: Optional[List[str]] = None
        self._cache: Dict[str, Tuple[Optional[Signature], Dict[str, Any]]] = {}
        self._requests: Dict[str, List[RequestObservation]] = {}

    def dataset_ids(self) -> List[str]:
        if self._pace.due(LISTING) or self._listing is None:
            self._listing = self._list()
        return list(self._listing)

    def _list(self) -> List[str]:
        found = []
        for path in sorted(self.root.glob(f"*{SUFFIX}")):
            found.append(f"original/{path.name[: -len(SUFFIX)]}")
        for path in sorted(self.root.glob(f"*/*{SUFFIX}")):
            found.append(f"{path.parent.name}/{path.name[: -len(SUFFIX)]}")
        return found

    def has(self, dataset_id: str) -> bool:
        """Whether this reader serves the dataset. A name that is not in the listing is
        looked for on disk before it is called unknown, so a file that has just arrived
        is served at once."""
        if dataset_id in self.dataset_ids():
            return True
        self._listing = self._list()
        return dataset_id in self._listing

    def _path(self, dataset_id: str) -> Path:
        if dataset_id not in self.dataset_ids():
            raise UnknownDataset(dataset_id)
        group, _, stem = dataset_id.partition("/")
        folder = self.root if group == "original" else self.root / group
        path = folder / f"{stem}{SUFFIX}"
        if not path.is_file():
            raise UnknownDataset(dataset_id)
        return path

    def _forget(self, dataset_id: str) -> None:
        self._cache.pop(dataset_id, None)
        self._requests.pop(dataset_id, None)
        self._pace.forget(dataset_id)

    def _document(self, dataset_id: str) -> Dict[str, Any]:
        held = self._cache.get(dataset_id)
        if held is not None and not self._pace.due(dataset_id):
            return held[1]
        try:
            path = self._path(dataset_id)
        except UnknownDataset:
            self._forget(dataset_id)
            raise
        now = signature(path)
        if held is not None and held[0] == now:
            return held[1]
        # New or changed: whatever was parsed before is dropped first, so a file that can
        # no longer be read is refused and never answered from its earlier content.
        self._forget(dataset_id)
        shown = path.relative_to(self.root).as_posix()
        document = read_object(path, dataset_id, shown)
        for key in COMMENTARY_KEYS:
            document.pop(key, None)
        if not isinstance(document.get("window"), dict):
            raise UnreadableDataset(dataset_id, shown, "the file has no window")
        self._cache[dataset_id] = (now, document)
        self._pace.due(dataset_id)
        return document

    def raw_context(self, dataset_id: str) -> Mapping[str, Any]:
        return self._document(dataset_id).get("context") or {}

    def datasets(self) -> Sequence[str]:
        return self.dataset_ids()

    def describe(self, dataset_id: str) -> DatasetInfo:
        return self.info(dataset_id)

    def requests(self, dataset_id: str, window: TimeWindow) -> Sequence[RequestObservation]:
        """One record per row, in file order. Rows are never merged: many identical
        requests can share a second. A row's time is whole seconds after the window start."""
        document = self._document(dataset_id)   # first, so a changed file drops the rows built from the old one
        if dataset_id not in self._requests:
            table = document.get("request_observations") or {}
            columns = list(table.get("columns") or [])
            start = self.info(dataset_id).window.start
            at_second: Dict[Any, datetime] = {}
            rows = []
            for position, values in enumerate(table.get("rows") or [], 1):
                row = dict(zip(columns, values))
                offset = row["timestamp"]
                if offset not in at_second:
                    at_second[offset] = start + timedelta(seconds=offset)
                rows.append(
                    RequestObservation(
                        dataset_id=dataset_id,
                        id=f"REQ-{position:05d}",
                        timestamp=at_second[offset],
                        route=row.get("route", ""),
                        service=row.get("service", ""),
                        outcome=row.get("outcome", ""),
                        attempt_number=int(row.get("attempt_number", 1)),
                        is_canary=bool(row.get("is_canary", False)),
                        mesh_rejected=bool(row.get("mesh_rejected", False)),
                        latency_ms=row.get("latency_ms"),
                    )
                )
            self._requests[dataset_id] = rows
        return [row for row in self._requests[dataset_id] if window.start <= row.timestamp < window.end]

    def services(self, dataset_id: str) -> Sequence[ServiceEntry]:
        return [
            ServiceEntry(str(raw["id"]), str(raw.get("owner", "")), bool(raw.get("edge_path", False)))
            for raw in self.raw_context(dataset_id).get("services") or []
        ]

    def all_series(self, dataset_id: str, window: TimeWindow) -> Sequence[MetricSeries]:
        """A compact total becomes observable when its entire interval has closed."""
        found = []
        for raw in self._document(dataset_id).get("metric_series") or []:
            end = parse_time(raw["window_end"])
            if parse_time(raw["window_start"]) < window.start or end > window.end:
                continue
            found.append(
                MetricSeries(
                    dataset_id, raw["id"], raw["name"], raw.get("labels") or {}, "window_total",
                    ((end, raw.get("value")),),
                )
            )
        return found

    def series(
        self, dataset_id: str, name: str, window: TimeWindow, matchers: Optional[Mapping[str, str]] = None
    ) -> Sequence[MetricSeries]:
        return [
            item for item in self.all_series(dataset_id, window)
            if item.name == name and all(item.labels.get(k) == v for k, v in (matchers or {}).items())
        ]

    # --- logs and traces ---------------------------------------------------------------

    def logs(
        self, dataset_id: str, window: TimeWindow, service: Optional[str] = None, trace_id: Optional[str] = None
    ) -> Sequence[LogLine]:
        """Log text is kept exactly as written. It is evidence to quote, never a command."""
        found = []
        for raw in self._document(dataset_id).get("log_lines") or []:
            moment = parse_time(raw["timestamp"])
            if not (window.start <= moment < window.end):
                continue
            if service is not None and raw.get("service") != service:
                continue
            if trace_id is not None and raw.get("trace_id") != trace_id:
                continue
            extra = {k: v for k, v in raw.items() if k not in LOG_FIELDS}
            found.append(
                LogLine(
                    dataset_id, raw["id"], moment, raw.get("service", ""), raw.get("level", ""),
                    raw.get("message", ""), raw.get("trace_id"), extra,
                )
            )
        return found

    def spans(self, dataset_id: str, window: TimeWindow, trace_id: Optional[str] = None) -> Sequence[Span]:
        """Undated compact spans can only be attributed to the full fixture window."""
        interval = self.info(dataset_id).window
        if window.start > interval.start or window.end < interval.end:
            return []
        found = []
        for raw in self._document(dataset_id).get("trace_spans") or []:
            if trace_id is not None and raw.get("trace_id") != trace_id:
                continue
            found.append(
                Span(
                    dataset_id, raw["id"], raw["trace_id"], raw["span_id"], raw.get("parent_span_id"),
                    raw.get("service", ""), raw.get("span_kind", ""), raw.get("status_code", ""),
                    dict(raw.get("attributes") or {}),
                )
            )
        return found

    # --- changes -----------------------------------------------------------------------

    def changes(self, dataset_id: str, window: TimeWindow) -> Sequence[ChangeEvent]:
        """Git revisions, and any action the platform itself is recorded as having taken.
        Oldest first. A revision is placed at its commit time, or at its sync time when
        only that is recorded. The event range is half-open. Merge and sync attributes
        become visible at their recorded times, including at the cutoff. Changes with
        no usable timeline position are marked `time_known: False` and shown last."""
        timed: List[ChangeEvent] = []
        untimed: List[ChangeEvent] = []

        def place(change_id: str, source: str, moment: Optional[datetime], attributes: Dict[str, Any]) -> None:
            if moment is None:
                attributes["time_known"] = False
                untimed.append(ChangeEvent(dataset_id, change_id, source, None, attributes))
            elif window.start <= moment < window.end:
                timed.append(ChangeEvent(dataset_id, change_id, source, moment, attributes))

        for raw in self._document(dataset_id).get("config_revisions") or []:
            attributes = {k: v for k, v in raw.items() if k != "id" and k not in TIME_FIELDS}
            times = {key: time_or_none(raw.get(key)) for key in TIME_FIELDS}
            at = times["committed_at"] or times["synced_at"]
            merged_at = times["merged_at"]
            if at is None and merged_at is not None and merged_at > window.end:
                continue
            attributes.update({key: moment for key, moment in times.items() if moment is not None and moment <= window.end})
            place(raw["id"], "git", at, attributes)
        attempt = self.raw_context(dataset_id).get("remediation_attempt")
        if attempt:
            attributes = {k: v for k, v in attempt.items() if k in ATTEMPT_FIELDS}
            place("context.remediation_attempt", "platform_action", time_or_none(attempt.get("at")), attributes)
        return sorted(timed, key=lambda change: change.at) + untimed

    def sources_searched(self, dataset_id: str) -> Sequence[str]:
        sources = ["git"]
        if self.raw_context(dataset_id).get("remediation_attempt"):
            sources.append("platform_action")
        return sources

    def environment(self, dataset_id: str) -> Mapping[str, Any]:
        """Declared facts: directory, edge path, controllers, pods, retry policy, emergency pattern."""
        return {k: v for k, v in self.raw_context(dataset_id).items() if k not in NOT_ENVIRONMENT}

    def info(self, dataset_id: str) -> DatasetInfo:
        document = self._document(dataset_id)
        window = TimeWindow(parse_time(document["window"]["start"]), parse_time(document["window"]["end"]))
        declared = self.raw_context(dataset_id).get("decision_time")
        return DatasetInfo(dataset_id, window, parse_time(declared) if declared else None)
