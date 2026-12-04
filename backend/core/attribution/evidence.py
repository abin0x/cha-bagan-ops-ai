"""Collect everything an attribution may look at, and turn it into signals.

A signal is a small fact with the records that show it, for example "flag UO, seen in
metric MET-x, log LOG-y and span SPN-z". Record ids repeat across datasets, so every
reference carries its dataset id.

A series with samples over time gives a signal only when it rose above its own earlier
level inside the signal window: a counter that has always ticked at the same slow rate
is the normal state, not a symptom. A series that is one total for its window has no
earlier level to compare with, so any activity counts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from core.domain.dataset import DatasetInfo
from core.domain.events import require_aware
from core.domain.telemetry import ChangeEvent, LogLine, MetricSeries, RequestObservation, Span, TimeWindow
from core.ports import ChangeEventSource, LogQuery, MetricsQuery, TraceQuery
from core.slo.engine import SloReport
from core.slo.measure import LatencyReport, latency_from_series, measure_observations
from core.slo.policy import SloPolicy
from core.slo.series import activity, rose

NO_FLAG = {"", "-", None}
_SELECTOR = re.compile(r"^(?P<name>[^{]+)\{(?P<body>.*)\}$")
_CLUSTER = re.compile(r"^(?:outbound|inbound)\|\d*\|[^|]*\|(?P<host>[^.|]+)")


@dataclass(frozen=True)
class Settings:
    """How far attribution looks and what it counts as a symptom. All from configuration."""

    change_lookback: timedelta = timedelta(days=14)
    signal_window: timedelta = timedelta(hours=1)
    signal_min_increase: float = 10
    signal_rise_factor: float = 3
    onset_tolerance: timedelta = timedelta(minutes=2)
    max_onset_delay: timedelta = timedelta(minutes=5)
    ended_after: timedelta = timedelta(minutes=5)
    mutating_verbs: Tuple[str, ...] = ("create", "update", "patch", "delete")
    platform_identities: Tuple[str, ...] = ()
    drift_events: Tuple[str, ...] = ("drift corrected", "self-heal")
    injection_patterns: Tuple[str, ...] = ()


DEFAULT_SETTINGS = Settings()


@dataclass(frozen=True)
class EvidenceRef:
    dataset_id: str
    id: str
    kind: str  # metric | log | trace | change | requests


@dataclass(frozen=True)
class Seen:
    """When a record showed its signal, and which services it names as the failing side."""

    first: Optional[datetime] = None
    last: Optional[datetime] = None
    subjects: Tuple[str, ...] = ()
    callers: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Bundle:
    dataset: DatasetInfo
    report: SloReport
    series: Tuple[MetricSeries, ...]
    logs: Tuple[LogLine, ...]
    spans: Tuple[Span, ...]
    changes: Tuple[ChangeEvent, ...]
    environment: Mapping[str, Any]
    sources_searched: Tuple[str, ...]
    canary_error_share: float
    settings: Settings = DEFAULT_SETTINGS
    latency: Optional[LatencyReport] = None
    known_services: Tuple[str, ...] = ()
    requests: Tuple[RequestObservation, ...] = ()

    @property
    def decision(self) -> datetime:
        return self.dataset.decision_time

    @property
    def signal_start(self) -> datetime:
        return max(self.dataset.window.start, self.decision - self.settings.signal_window)


def dataset_at(dataset: DatasetInfo, as_of: Optional[datetime]) -> DatasetInfo:
    """Describe the interval visible at one decision without changing the source metadata."""
    decision = dataset.decision_time if as_of is None else require_aware(as_of, "as_of")
    if not dataset.window.start <= decision <= dataset.decision_time:
        raise ValueError("as_of must lie inside the telemetry window")
    if decision == dataset.decision_time and decision >= dataset.window.end:
        return dataset
    return replace(
        dataset, window=TimeWindow(dataset.window.start, min(dataset.window.end, decision)),
        declared_decision_time=decision,
    )


def gather(
    metrics: MetricsQuery, logs: LogQuery, traces: TraceQuery, changes: ChangeEventSource,
    policy: SloPolicy, dataset_id: str, settings: Settings = DEFAULT_SETTINGS,
    *, as_of: Optional[datetime] = None,
) -> Bundle:
    source = metrics.describe(dataset_id)
    dataset = dataset_at(source, as_of)
    rows = tuple(metrics.requests(dataset_id, dataset.window))
    failed = [row for row in rows if row.outcome == "error"]
    share = sum(1 for row in failed if row.is_canary) / len(failed) if failed else 0.0
    decision = dataset.decision_time
    edge = decision + timedelta(microseconds=1)
    recent_start = max(dataset.window.start, decision - settings.signal_window)
    series = tuple(item for item in metrics.all_series(dataset_id, dataset.window) if item.points)
    history = changes.changes(dataset_id, TimeWindow(decision - settings.change_lookback, edge))
    return Bundle(
        dataset=dataset,
        report=measure_observations(rows, series, policy, dataset),
        series=series,
        logs=tuple(logs.logs(dataset_id, TimeWindow(recent_start, edge))),
        spans=tuple(traces.spans(dataset_id, TimeWindow(recent_start, decision))),
        changes=tuple(change for change in history if change.at is not None or decision >= source.window.end),
        environment=changes.environment(dataset_id),
        sources_searched=tuple(changes.sources_searched(dataset_id)),
        canary_error_share=share,
        settings=settings,
        latency=latency_from_series(series, policy, dataset),
        known_services=tuple(entry.id for entry in metrics.services(dataset_id)),
        requests=rows,
    )


def _value(series: MetricSeries):
    return series.points[-1][1] if series.points else None


def leaf_error_spans(spans: Sequence[Span]) -> List[Span]:
    """Failing spans with no failing child: where the failure was produced."""
    failing = [s for s in spans if s.status == "ERROR"]
    parents = {s.parent_span_id for s in failing if s.parent_span_id}
    known = {(s.trace_id, s.span_id) for s in spans}
    # A failing outbound call that lost its parent link: the service that made it did
    # not fail on its own, even though no child hangs under its server span.
    detached = {
        (s.trace_id, s.service) for s in failing
        if s.kind == "CLIENT" and (not s.parent_span_id or (s.trace_id, s.parent_span_id) not in known)
    }
    return [
        s for s in failing
        if s.span_id not in parents and not (s.kind == "SERVER" and (s.trace_id, s.service) in detached)
    ]


def service_of_cluster(text: Any) -> Optional[str]:
    match = _CLUSTER.match(str(text or ""))
    return match.group("host") if match else None


def _series_subjects(labels: Mapping[str, str]) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """(the side that failed, the callers that saw it). The upstream a proxy was talking
    to is the failing side; the workload running the proxy is the caller."""
    upstream = [labels.get("destination_service"), service_of_cluster(labels.get("cluster"))]
    upstream = [name for name in upstream if name]
    callers = [labels.get(key) for key in ("source_workload",) if labels.get(key)]
    if not upstream:
        upstream = [labels[key] for key in ("workload", "service", "deployment") if labels.get(key)]
    elif labels.get("workload") and labels["workload"] not in upstream:
        callers.append(labels["workload"])
    return tuple(dict.fromkeys(upstream)), tuple(dict.fromkeys(callers))


def _record_subjects(attributes: Mapping[str, Any], own_service: str) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    upstream = [attributes.get("server.address"), service_of_cluster(attributes.get("upstream_cluster"))]
    upstream = [str(name) for name in upstream if name]
    if upstream:
        return tuple(dict.fromkeys(upstream)), ((own_service,) if own_service else ())
    return ((own_service,) if own_service else ()), ()


@dataclass
class Signals:
    found: Dict[str, List[EvidenceRef]] = field(default_factory=dict)
    seen: Dict[Tuple[str, str], Seen] = field(default_factory=dict)
    selected: Dict[str, List[Tuple[MetricSeries, EvidenceRef]]] = field(default_factory=dict)
    present_counters: Set[str] = field(default_factory=set)

    def get(self, name: str, default=None):
        return self.found.get(name, default if default is not None else [])

    def items(self):
        return self.found.items()

    def when(self, ref: EvidenceRef) -> Seen:
        return self.seen.get((ref.kind, ref.id), Seen())


def signals(bundle: Bundle, canary_dominant_share: float) -> Signals:
    """Signal name -> the records that show it, with when and about whom."""
    out = Signals()
    data = bundle.dataset.dataset_id
    cfg = bundle.settings
    start, end = bundle.signal_start, bundle.decision + timedelta(microseconds=1)

    def add(name: str, record_id: str, kind: str, seen: Optional[Seen] = None) -> None:
        ref = EvidenceRef(data, record_id, kind)
        out.found.setdefault(name, []).append(ref)
        if seen is not None:
            out.seen.setdefault((kind, record_id), seen)

    for series in bundle.series:
        out.present_counters.add(series.name)
        found = activity(series, start, end)
        subjects, callers = _series_subjects(series.labels)
        seen = Seen(found.first_seen, found.last_seen, subjects, callers)
        minimum = 1 if series.kind == "gauge" else cfg.signal_min_increase
        up = rose(found, minimum, cfg.signal_rise_factor)
        flag = series.labels.get("response_flags")
        if flag not in NO_FLAG and up:
            add(f"flag:{flag}", series.id, "metric", seen)
        if up:
            add(f"counter:{series.name}", series.id, "metric", seen)
            out.selected.setdefault(series.name, []).append((series, EvidenceRef(data, series.id, "metric")))
            out.seen.setdefault(("metric", series.id), seen)
        if not found.has_history and _value(series) == 0:
            add(f"zero:{series.name}", series.id, "metric", seen)
    for line in bundle.logs:
        subjects, callers = _record_subjects(line.attributes, line.service)
        seen = Seen(line.timestamp, line.timestamp, subjects, callers)
        flag = line.attributes.get("response_flags")
        if flag not in NO_FLAG:
            add(f"flag:{flag}", line.id, "log", seen)
        add(f"log:{line.message}", line.id, "log", seen)
    for span in bundle.spans:
        subjects, callers = _record_subjects(span.attributes, span.service)
        seen = Seen(span.start, span.start, subjects, callers)
        flag = span.attributes.get("response_flags")
        if flag not in NO_FLAG and span.status == "ERROR":
            add(f"flag:{flag}", span.id, "trace", seen)
        if span.status == "ERROR":
            for key, value in span.attributes.items():
                if isinstance(value, str):
                    add(f"span:{key}={value}", span.id, "trace", seen)
    for span in leaf_error_spans(bundle.spans):
        if span.kind == "SERVER":
            add("leaf_server_error", span.id, "trace", Seen(span.start, span.start, (span.service,), ()))
    if bundle.report.raw_errors and bundle.canary_error_share >= canary_dominant_share:
        add("canary_dominant", "request_observations", "requests")
    return out


def matching(found: Any, wanted: str) -> List[EvidenceRef]:
    """Records for one `when` entry.

    counter:, zero:, log:, span:   match on contained text
    series:name{label=pattern,..}  a rising series with that name whose labels match
    anything else                  the exact signal name
    """
    table = found.found if isinstance(found, Signals) else found
    kind, _, text = wanted.partition(":")
    if kind == "series" and isinstance(found, Signals):
        match = _SELECTOR.match(text)
        name, body = (match.group("name"), match.group("body")) if match else (text, "")
        wanted_labels = [part.split("=", 1) for part in body.split(",") if "=" in part]
        refs = []
        for series, ref in found.selected.get(name.strip(), []):
            if all(k.strip() in series.labels and re.fullmatch(v.strip(), series.labels[k.strip()]) for k, v in wanted_labels):
                refs.append(ref)
        return refs
    if kind in ("counter", "zero", "log", "span") and text:
        refs: List[EvidenceRef] = []
        for name, items in table.items():
            if name.startswith(f"{kind}:") and text in name[len(kind) + 1:]:
                refs.extend(items)
        return refs
    return list(table.get(wanted, []))


def trace_gaps(spans: Sequence[Span]) -> List[str]:
    """Things about the traces that limit what can be read from them."""
    gaps: List[str] = []
    by_trace: Dict[str, List[Span]] = {}
    for span in spans:
        by_trace.setdefault(span.trace_id, []).append(span)
    two_roots = orphans = 0
    longer: List[str] = []
    for trace_id, members in by_trace.items():
        ids = {s.span_id: s for s in members}
        roots = [s for s in members if not s.parent_span_id]
        if len(roots) > 1:
            two_roots += 1
        orphans += sum(1 for s in members if s.parent_span_id and s.parent_span_id not in ids)
        for child in members:
            parent = ids.get(child.parent_span_id or "")
            if parent and child.duration_ms is not None and parent.duration_ms is not None \
                    and child.duration_ms > parent.duration_ms:
                longer.append(
                    f"{child.id} ({child.service}, {child.kind}, {child.duration_ms:g} ms) under {parent.id} "
                    f"({parent.service}, {parent.kind}, {parent.duration_ms:g} ms)"
                )
    if two_roots:
        gaps.append(f"{two_roots} trace(s) have more than one root span: caller and callee could not be joined")
    if orphans:
        gaps.append(f"{orphans} span(s) name a parent that is not in the trace data")
    if longer:
        gaps.append(f"{len(longer)} span(s) last longer than their parent, for example {longer[0]}: "
                    "the durations contradict each other and are not used to locate the delay")
    return gaps
