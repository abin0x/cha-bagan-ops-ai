"""Reads the time-series fixture files: cumulative counters, OTLP traces and logs, and
change events from Git, GitOps controllers, the Kubernetes audit log and feature flags.

This is an anti-corruption layer. Everything is translated to the core's records here:
label and attribute names that differ between producers are mapped through a short,
explicit alias list (an unknown name is kept as it is, never guessed), and the keys that
describe the intended answer are discarded before anything else can see them.
"""
from __future__ import annotations

import json
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from adapters.fixtures.part1 import UnknownDataset, parse_time
from core.domain.dataset import DatasetInfo, ServiceEntry
from core.domain.telemetry import ChangeEvent, LogLine, MetricSeries, RequestObservation, Span, TimeWindow

# Commentary written for a human reader of the fixture. Never evidence.
COMMENTARY_KEYS = frozenset({"scenario", "title", "notes"})
EVENT_COMMENTARY = frozenset({"note"})
ANSWER_FLAGS = frozenset({"active_at_end"})
# The listing that sits beside the datasets describes them for a reader; it is never opened.
SKIP_STEMS = frozenset({"index"})
COMPACT_SUFFIX = ".compact.json"

# The same thing under two names. Left side as found, right side as the core knows it.
ATTRIBUTE_ALIASES = {
    "Service_Name": "service.name",
    "http.status_code": "http.response.status_code",
}
SPAN_KINDS = {1: "INTERNAL", 2: "SERVER", 3: "CLIENT", 4: "PRODUCER", 5: "CONSUMER"}
SPAN_STATUS = {0: "UNSET", 1: "OK", 2: "ERROR"}
OBJECT_KINDS = {
    "destinationrules": "DestinationRule", "virtualservices": "VirtualService", "envoyfilters": "EnvoyFilter",
    "deployments": "Deployment", "configmaps": "ConfigMap",
}
SOURCES = ("git", "gitops", "k8s_audit", "feature_flag")
UNKNOWN = {"unknown", "", None}


def _plain(value: Mapping[str, Any]) -> Any:
    for key in ("stringValue", "intValue", "doubleValue", "boolValue"):
        if key in value:
            raw = value[key]
            return int(raw) if key == "intValue" else raw
    return None


def _attributes(items: Optional[Sequence[Mapping[str, Any]]]) -> Dict[str, Any]:
    found: Dict[str, Any] = {}
    for item in items or ():
        key = ATTRIBUTE_ALIASES.get(item.get("key"), item.get("key"))
        found[key] = _plain(item.get("value") or {})
    return found


def _known(value: Any) -> Any:
    """History that was rewritten says "unknown"; the core gets nothing rather than a word."""
    if isinstance(value, str) and (value in UNKNOWN or value.startswith("unknown ")):
        return None
    return value


def _object_from_path(path: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    if not path or "/" not in path:
        return None, None
    folder, _, name = path.rpartition("/")
    kind = OBJECT_KINDS.get(folder.rsplit("/", 1)[-1])
    stem = name.rsplit(".", 1)[0]
    return (kind, stem) if kind else (None, None)


class Part2Fixtures:
    """Datasets are the JSON files with a stepped window, found by listing sub-directories of
    `root`. A dataset id is `<directory name>/<file stem>`."""

    def __init__(self, root: Path, keep: int = 3) -> None:
        self.root = Path(root)
        self._keep = keep
        self._cache_lock = RLock()
        self._documents: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._series: "OrderedDict[str, List[MetricSeries]]" = OrderedDict()
        self._paths: Optional[Dict[str, Path]] = None

    # --- finding -----------------------------------------------------------------------

    @staticmethod
    def _is_stepped(path: Path) -> bool:
        try:
            with open(path, encoding="utf-8") as handle:
                head = handle.read(600)
        except OSError:
            return False
        return '"step_seconds"' in head

    def _index(self) -> Dict[str, Path]:
        with self._cache_lock:
            if self._paths is None:
                found: Dict[str, Path] = {}
                for pattern in ("*/*.json", "*/*/*.json"):
                    for path in sorted(self.root.glob(pattern)):
                        if path.stem in SKIP_STEMS or path.name.endswith(COMPACT_SUFFIX) or not self._is_stepped(path):
                            continue
                        found.setdefault(f"{path.parent.name}/{path.stem}", path)
                self._paths = found
            return self._paths

    def datasets(self) -> Sequence[str]:
        return list(self._index())

    def _document(self, dataset_id: str) -> Dict[str, Any]:
        with self._cache_lock:
            if dataset_id in self._documents:
                self._documents.move_to_end(dataset_id)
                return self._documents[dataset_id]
            path = self._index().get(dataset_id)
            if path is None:
                raise UnknownDataset(dataset_id)
            with open(path, encoding="utf-8") as handle:
                document = json.load(handle)
            for key in COMMENTARY_KEYS:
                document.pop(key, None)
            self._documents[dataset_id] = document
            while len(self._documents) > self._keep:
                dropped, _ = self._documents.popitem(last=False)
                self._series.pop(dropped, None)
            return document

    # --- description -------------------------------------------------------------------

    def describe(self, dataset_id: str) -> DatasetInfo:
        window = self._document(dataset_id)["window"]
        return DatasetInfo(dataset_id, TimeWindow(parse_time(window["start"]), parse_time(window["end"])))

    def services(self, dataset_id: str) -> Sequence[ServiceEntry]:
        """These files carry no service directory."""
        self._document(dataset_id)
        return []

    def requests(self, dataset_id: str, window: TimeWindow) -> Sequence[RequestObservation]:
        """These files carry series only, no per-request rows."""
        self._document(dataset_id)
        return []

    # --- metrics -----------------------------------------------------------------------

    def all_series(self, dataset_id: str, window: TimeWindow) -> Sequence[MetricSeries]:
        """One sample per step. A sample of None is a scrape that did not happen."""
        with self._cache_lock:
            document = self._document(dataset_id)
            start = parse_time(document["window"]["start"])
            end = parse_time(document["window"]["end"])
            series = self._series.get(dataset_id)
            if series is None:
                step = timedelta(seconds=int(document["window"].get("step_seconds", 60)))
                moments: List[datetime] = []
                series = []
                for position, raw in enumerate(document.get("counters") or [], 1):
                    values = raw.get("values") or []
                    while len(moments) < len(values):
                        moments.append(start + len(moments) * step)
                    labels = {ATTRIBUTE_ALIASES.get(k, k): str(v) for k, v in (raw.get("labels") or {}).items()}
                    kind = "gauge" if raw.get("type") == "gauge" else "counter"
                    series.append(
                        MetricSeries(dataset_id, f"SER-{position:03d}", raw["name"], labels, kind,
                                     tuple(zip(moments, values)))
                    )
                if dataset_id in self._documents:
                    self._series[dataset_id] = series
        if window.start <= start and window.end >= end:
            return list(series)
        return [
            MetricSeries(s.dataset_id, s.id, s.name, s.labels, s.kind,
                         tuple(p for p in s.points if window.start <= p[0] < window.end))
            for s in series
        ]

    def series(
        self, dataset_id: str, name: str, window: TimeWindow, matchers: Optional[Mapping[str, str]] = None
    ) -> Sequence[MetricSeries]:
        return [
            item for item in self.all_series(dataset_id, window)
            if item.name == name and all(item.labels.get(k) == v for k, v in (matchers or {}).items())
        ]

    # --- logs and traces ---------------------------------------------------------------

    def _zone(self, dataset_id: str):
        return self.describe(dataset_id).window.start.tzinfo

    def _moment(self, nanos: Any, zone) -> Optional[datetime]:
        if nanos in (None, "", "0", 0):
            return None
        whole = int(nanos)
        moment = datetime.fromtimestamp(whole // 1_000_000_000, tz=timezone.utc)
        return (moment + timedelta(microseconds=(whole % 1_000_000_000) // 1000)).astimezone(zone)

    def logs(
        self, dataset_id: str, window: TimeWindow, service: Optional[str] = None, trace_id: Optional[str] = None
    ) -> Sequence[LogLine]:
        """Log text is kept exactly as written. It is evidence to quote, never a command."""
        zone = self._zone(dataset_id)
        found: List[LogLine] = []
        position = 0
        groups = ((self._document(dataset_id).get("otlp") or {}).get("logs") or {}).get("resourceLogs") or []
        for group in groups:
            resource = _attributes((group.get("resource") or {}).get("attributes"))
            for scope in group.get("scopeLogs") or []:
                for raw in scope.get("logRecords") or []:
                    position += 1
                    attributes = _attributes(raw.get("attributes"))
                    name = resource.get("service.name") or attributes.get("service.name") or ""
                    moment = self._moment(raw.get("timeUnixNano"), zone)
                    trace = raw.get("traceId") or None
                    if moment is None or not (window.start <= moment < window.end):
                        continue
                    if (service is not None and name != service) or (trace_id is not None and trace != trace_id):
                        continue
                    found.append(
                        LogLine(
                            dataset_id, f"LOG-{position:03d}", moment, str(name), str(raw.get("severityText", "")),
                            str(_plain(raw.get("body") or {}) or ""), trace, attributes,
                        )
                    )
        return found

    def spans(self, dataset_id: str, window: TimeWindow, trace_id: Optional[str] = None) -> Sequence[Span]:
        dataset_window = self.describe(dataset_id).window
        zone = dataset_window.start.tzinfo
        found: List[Span] = []
        position = 0
        groups = ((self._document(dataset_id).get("otlp") or {}).get("traces") or {}).get("resourceSpans") or []
        for group in groups:
            resource = _attributes((group.get("resource") or {}).get("attributes"))
            for scope in group.get("scopeSpans") or []:
                for raw in scope.get("spans") or []:
                    position += 1
                    if trace_id is not None and raw.get("traceId") != trace_id:
                        continue
                    start = self._moment(raw.get("startTimeUnixNano"), zone)
                    end = self._moment(raw.get("endTimeUnixNano"), zone)
                    if start is not None and not window.contains(start):
                        continue
                    # A complete span exposes its outcome and duration at its end time.
                    available_at = end if start is not None and end is not None else dataset_window.end
                    if available_at > window.end:
                        continue
                    attributes = _attributes(raw.get("attributes"))
                    attributes.setdefault("span.name", raw.get("name"))
                    found.append(
                        Span(
                            dataset_id, f"SPN-{position:03d}", raw.get("traceId", ""), raw.get("spanId", ""),
                            raw.get("parentSpanId") or None, str(resource.get("service.name", "")),
                            SPAN_KINDS.get(raw.get("kind"), "UNSPECIFIED"),
                            SPAN_STATUS.get((raw.get("status") or {}).get("code", 0), "UNSET"), attributes, start,
                            (end - start).total_seconds() * 1000 if start and end else None,
                        )
                    )
        return found

    # --- changes -----------------------------------------------------------------------

    def changes(self, dataset_id: str, window: TimeWindow) -> Sequence[ChangeEvent]:
        """Changes in the window and, once the dataset is sealed, untimed records."""
        timed: List[ChangeEvent] = []
        untimed: List[ChangeEvent] = []
        sealed = window.end >= self.describe(dataset_id).window.end
        for position, raw in enumerate(self._document(dataset_id).get("change_events") or [], 1):
            source = str(raw.get("source", "unknown"))
            body = {k: _known(v) for k, v in raw.items() if k not in EVENT_COMMENTARY and k not in ("source", "at")}
            attributes: Dict[str, Any] = dict(body)
            if source == "git":
                kind, name = _object_from_path(body.get("path"))
                attributes.update(
                    object_kind=kind, object_name=name, repository=body.get("repo"), commit_sha=body.get("sha"),
                    previous_value=body.get("previous"), current_value=body.get("current"),
                )
            elif source == "k8s_audit":
                kind, _, name = str(body.get("resource") or "").partition("/")
                attributes.update(
                    object_kind=kind or None, object_name=name or None, author=body.get("user"),
                    previous_value=body.get("previous"), current_value=body.get("value"),
                )
            elif source == "feature_flag":
                attributes.update(
                    object_kind="FeatureFlag", object_name=body.get("flag"), field="state", author=body.get("actor"),
                    previous_value=body.get("previous"), current_value=body.get("current"),
                )
            for key in ("repo", "sha", "previous", "current", "value"):
                attributes.pop(key, None)
            moment = parse_time(raw["at"]) if raw.get("at") else None
            if source == "git" and moment is not None:
                attributes["committed_at"] = moment
            if moment is None:
                if sealed:
                    attributes["time_known"] = False
                    untimed.append(ChangeEvent(dataset_id, f"CHG-{position:03d}", source, None, attributes))
            elif window.contains(moment):
                timed.append(ChangeEvent(dataset_id, f"CHG-{position:03d}", source, moment, attributes))
        return sorted(timed, key=lambda change: change.at) + untimed

    def sources_searched(self, dataset_id: str) -> Sequence[str]:
        self._document(dataset_id)
        return list(SOURCES)

    def environment(self, dataset_id: str) -> Mapping[str, Any]:
        """Declared facts: mesh mode, protocol, controllers, sync windows, exported proxy stats."""
        context = dict(self._document(dataset_id).get("context") or {})
        if "sync_windows" in context:
            context["sync_windows"] = [
                {k: v for k, v in item.items() if k not in ANSWER_FLAGS} for item in context["sync_windows"]
            ]
        return context
