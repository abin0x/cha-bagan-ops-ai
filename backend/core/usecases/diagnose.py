"""Use case: diagnose one dataset. Time base first, then indicator, attribution, severity."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from core.attribution.engine import Attribution, MechanismTable, attribute
from core.attribution.evidence import Bundle, dataset_at, gather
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
    *, as_of: Optional[datetime] = None,
) -> Diagnosis:
    """Raises TimeBasesDiffer when the clock and the telemetry disagree."""
    _, diagnosis = diagnosis_snapshot(metrics, logs, traces, changes, clock, policy, table, dataset_id, max_skew,
                                      as_of=as_of)
    return diagnosis


def diagnosis_snapshot(
    metrics: MetricsQuery, logs: LogQuery, traces: TraceQuery, changes: ChangeEventSource, clock: Clock,
    policy: SloPolicy, table: MechanismTable, dataset_id: str, max_skew: timedelta,
    *, as_of: Optional[datetime] = None,
) -> tuple[Bundle, Diagnosis]:
    """Return the diagnosis and the exact reads that produced it."""
    dataset = dataset_at(metrics.describe(dataset_id), as_of)
    time_base = establish_time_base(clock.now(), dataset, max_skew)
    bundle = gather(metrics, logs, traces, changes, policy, dataset_id, table.settings, as_of=as_of)
    attribution = attribute(bundle, table)
    return bundle, Diagnosis(
        time_base=time_base,
        report=bundle.report,
        attribution=attribution,
        severity=severity_of(
            bundle.report.alert, attribution, table.severity, bundle.latency.alert if bundle.latency else None,
            ladder=bundle.report.tiers,
        ),
        amplification=amplification(bundle.requests),
        latency=bundle.latency,
    )
