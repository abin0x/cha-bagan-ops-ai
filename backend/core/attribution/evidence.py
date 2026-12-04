"""Collect everything an attribution may look at, and turn it into signals.

A signal is a small fact with the records that show it, for example "flag UO, seen in
metric MET-x, log LOG-y and span SPN-z". Record ids repeat across datasets, so every
reference carries its dataset id.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Dict, List, Mapping, Sequence, Tuple

from core.domain.dataset import DatasetInfo
from core.domain.telemetry import ChangeEvent, LogLine, MetricSeries, Span, TimeWindow
from core.ports import ChangeEventSource, LogQuery, MetricsQuery, TraceQuery
from core.slo.engine import SloReport, evaluate
from core.slo.policy import SloPolicy

CHANGE_LOOK_BACK = timedelta(days=30)
NO_FLAG = {"", "-", None}


@dataclass(frozen=True)
class EvidenceRef:
    dataset_id: str
    id: str
    kind: str  # metric | log | trace | change | requests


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


def gather(
    metrics: MetricsQuery, logs: LogQuery, traces: TraceQuery, changes: ChangeEventSource,
    policy: SloPolicy, dataset_id: str,
) -> Bundle:
    dataset = metrics.describe(dataset_id)
    rows = metrics.requests(dataset_id, dataset.window)
    failed = [row for row in rows if row.outcome == "error"]
    share = sum(1 for row in failed if row.is_canary) / len(failed) if failed else 0.0
    look_back = TimeWindow(dataset.window.start - CHANGE_LOOK_BACK, dataset.decision_time + timedelta(microseconds=1))
    return Bundle(
        dataset=dataset,
        report=evaluate(rows, policy, dataset),
        series=tuple(metrics.all_series(dataset_id, dataset.window)),
        logs=tuple(logs.logs(dataset_id, dataset.window)),
        spans=tuple(traces.spans(dataset_id, dataset.window)),
        changes=tuple(changes.changes(dataset_id, look_back)),
        environment=changes.environment(dataset_id),
        sources_searched=tuple(changes.sources_searched(dataset_id)),
        canary_error_share=share,
    )


def _value(series: MetricSeries):
    return series.points[-1][1] if series.points else None


def leaf_error_spans(spans: Sequence[Span]) -> List[Span]:
    """Failing spans with no failing child: where the failure was produced."""
    failing = [s for s in spans if s.status == "ERROR"]
    parents = {s.parent_span_id for s in failing if s.parent_span_id}
    return [s for s in failing if s.span_id not in parents]


def signals(bundle: Bundle, canary_dominant_share: float) -> Dict[str, List[EvidenceRef]]:
    """Signal name -> the records that show it."""
    found: Dict[str, List[EvidenceRef]] = {}
    data = bundle.dataset.dataset_id

    def add(name: str, record_id: str, kind: str) -> None:
        found.setdefault(name, []).append(EvidenceRef(data, record_id, kind))

    for series in bundle.series:
        value = _value(series)
        flag = series.labels.get("response_flags")
        if flag not in NO_FLAG and value:
            add(f"flag:{flag}", series.id, "metric")
        if value is not None and value > 0:
            add(f"counter:{series.name}", series.id, "metric")
        if value == 0:
            add(f"zero:{series.name}", series.id, "metric")
    for line in bundle.logs:
        flag = line.attributes.get("response_flags")
        if flag not in NO_FLAG:
            add(f"flag:{flag}", line.id, "log")
        add(f"log:{line.message}", line.id, "log")
    for span in bundle.spans:
        flag = span.attributes.get("response_flags")
        if flag not in NO_FLAG and span.status == "ERROR":
            add(f"flag:{flag}", span.id, "trace")
        if span.status == "ERROR":
            for key, value in span.attributes.items():
                if isinstance(value, str):
                    add(f"span:{key}={value}", span.id, "trace")
    for span in leaf_error_spans(bundle.spans):
        if span.kind == "SERVER":
            add("leaf_server_error", span.id, "trace")
    if bundle.report.raw_errors and bundle.canary_error_share >= canary_dominant_share:
        add("canary_dominant", "request_observations", "requests")
    return found


def matching(found: Mapping[str, List[EvidenceRef]], wanted: str) -> List[EvidenceRef]:
    """Records for one `when` entry. Counters, zeros and logs match on contained text."""
    kind, _, text = wanted.partition(":")
    if kind in ("counter", "zero", "log", "span") and text:
        refs: List[EvidenceRef] = []
        for name, items in found.items():
            if name.startswith(f"{kind}:") and text in name[len(kind) + 1:]:
                refs.extend(items)
        return refs
    return list(found.get(wanted, []))
