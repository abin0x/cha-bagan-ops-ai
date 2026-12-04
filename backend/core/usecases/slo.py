"""Use case: evaluate the SLO for one dataset.

The order matters. First agree on the time base; only then compute. A caller cannot get
a report for telemetry the platform clock disagrees with.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, List, Mapping, Optional, Sequence, Tuple

from core.decision.time_base import TimeBase, establish_time_base
from core.ports import Clock, MetricsQuery
from core.slo.engine import SloReport, evaluate
from core.domain.telemetry import MetricSeries
from core.slo.policy import SloPolicy, parse_policy


@dataclass(frozen=True)
class SloEvaluation:
    time_base: TimeBase
    report: SloReport


def evaluate_dataset(
    metrics: MetricsQuery, clock: Clock, policy: SloPolicy, dataset_id: str, max_skew: timedelta,
    as_of: Optional[datetime] = None,
) -> SloEvaluation:
    """Raises TimeBasesDiffer when the clock and the telemetry disagree."""
    dataset = metrics.describe(dataset_id)
    time_base = establish_time_base(clock.now(), dataset, max_skew)
    if as_of is not None and not (dataset.window.start <= as_of <= dataset.decision_time):
        raise ValueError("as_of must lie inside the telemetry window")
    observations = metrics.requests(dataset_id, dataset.window)
    return SloEvaluation(time_base, evaluate(observations, policy, dataset, as_of=as_of))


@dataclass(frozen=True)
class ServiceSlo:
    """basis: edge_requests          request observations at the edge name this service
              no_edge_observations   on the edge path, but no request observation names it;
                                     the report is empty and nothing is estimated
              internal_metrics_only  off the edge path: no user-facing objective"""

    service: str
    owner: str
    edge_path: bool
    basis: str
    report: Optional[SloReport]
    internal_series: Tuple[MetricSeries, ...]


def _names(series: MetricSeries, service: str) -> bool:
    """True when a label value is the service, or addresses it (cluster and host names)."""
    for value in series.labels.values():
        text = str(value)
        if text == service or f"|{service}." in text or text.startswith(f"{service}."):
            return True
    return False


def evaluate_services(
    metrics: MetricsQuery, clock: Clock, policy_source: Mapping[str, Any], dataset_id: str, max_skew: timedelta,
) -> Sequence[ServiceSlo]:
    """One entry per service in the dataset directory. Raises TimeBasesDiffer like evaluate_dataset."""
    dataset = metrics.describe(dataset_id)
    establish_time_base(clock.now(), dataset, max_skew)
    observations = metrics.requests(dataset_id, dataset.window)
    series = metrics.all_series(dataset_id, dataset.window)
    result: List[ServiceSlo] = []
    for entry in metrics.services(dataset_id):
        internal = tuple(item for item in series if _names(item, entry.id))
        if not entry.edge_path:
            result.append(ServiceSlo(entry.id, entry.owner, False, "internal_metrics_only", None, internal))
            continue
        rows = [row for row in observations if row.service == entry.id]
        report = evaluate(rows, parse_policy(policy_source, entry.id), dataset)
        basis = "edge_requests" if rows else "no_edge_observations"
        result.append(ServiceSlo(entry.id, entry.owner, True, basis, report, internal))
    return result
