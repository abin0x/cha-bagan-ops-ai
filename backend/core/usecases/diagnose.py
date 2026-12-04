"""Use case: diagnose one dataset. Time base first, then indicator, attribution, severity."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from core.attribution.engine import Attribution, MechanismTable, attribute
from core.attribution.evidence import gather
from core.slo.measure import LatencyReport
from core.decision.severity import Severity, severity_of
from core.decision.time_base import TimeBase, establish_time_base
from core.ports import ChangeEventSource, Clock, LogQuery, MetricsQuery, TraceQuery
from core.slo.amplification import Amplification, amplification
from core.slo.engine import SloReport
from core.slo.policy import SloPolicy


@dataclass(frozen=True)
class Diagnosis:
    time_base: TimeBase
    report: SloReport
    attribution: Attribution
    severity: Severity
    amplification: Amplification
    latency: Optional[LatencyReport] = None


def diagnose(
    metrics: MetricsQuery, logs: LogQuery, traces: TraceQuery, changes: ChangeEventSource, clock: Clock,
    policy: SloPolicy, table: MechanismTable, dataset_id: str, max_skew: timedelta,
) -> Diagnosis:
    """Raises TimeBasesDiffer when the clock and the telemetry disagree."""
    dataset = metrics.describe(dataset_id)
    time_base = establish_time_base(clock.now(), dataset, max_skew)
    bundle = gather(metrics, logs, traces, changes, policy, dataset_id, table.settings)
    attribution = attribute(bundle, table)
    return Diagnosis(
        time_base=time_base,
        report=bundle.report,
        attribution=attribution,
        severity=severity_of(
            bundle.report.alert, attribution, table.severity, bundle.latency.alert if bundle.latency else None
        ),
        amplification=amplification(metrics.requests(dataset_id, dataset.window)),
        latency=bundle.latency,
    )
