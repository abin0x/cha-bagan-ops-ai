"""Use case: evaluate the SLO for one dataset.

The order matters. First agree on the time base; only then compute. A caller cannot get
a report for telemetry the platform clock disagrees with.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from core.decision.time_base import TimeBase, establish_time_base
from core.ports import Clock, MetricsQuery
from core.slo.engine import SloReport, evaluate
from core.slo.policy import SloPolicy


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
