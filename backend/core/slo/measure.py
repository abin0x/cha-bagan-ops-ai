"""Measure the indicator from whatever the source has.

    request rows    every exclusion is applied per request (core.slo.engine.evaluate)
    counters only   the indicator is built from the series named in the policy; a rule
                    that needs a per-request flag cannot be applied and the report says so

The latency indicator is measured from histogram buckets with the same step arithmetic.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from core.domain.dataset import DatasetInfo
from core.domain.events import require_aware
from core.domain.telemetry import MetricSeries, RequestObservation
from core.ports import MetricsQuery
from core.slo.engine import (
    Alert, Bucket, ExclusionCount, Sample, SloReport, TierResult, alert_of, budget_for, burn_of, evaluate, ladder,
    rate_of,
)
from core.slo.impact import impact_of
from core.slo.policy import SloPolicy
from core.slo.series import summed


def _fits(labels: Mapping[str, str], matchers: Sequence[Tuple[str, str]]) -> bool:
    return all(key in labels and re.fullmatch(pattern, str(labels[key])) for key, pattern in matchers)


def _steps(parts: Sequence[MetricSeries]) -> Dict[datetime, Tuple[Optional[float], bool]]:
    return summed(parts) if parts else {}


def _when(moments: Sequence[datetime]) -> str:
    if len(moments) == 1:
        return moments[0].isoformat()
    return f"{moments[0].isoformat()} to {moments[-1].isoformat()}"


def from_series(
    series: Sequence[MetricSeries], policy: SloPolicy, dataset: DatasetInfo, as_of: Optional[datetime] = None
) -> SloReport:
    decision = require_aware(as_of, "as_of") if as_of is not None else dataset.decision_time
    spec = policy.series_indicator
    notes: List[str] = []
    served: List[MetricSeries] = []
    failed_calls: List[MetricSeries] = []
    if spec is None:
        notes.append("no request rows, and the policy names no series to build the indicator from")
    else:
        for item in series:
            if item.name != spec.metric or item.kind != "counter" or any(l in item.labels for l in spec.breakdown_labels):
                continue
            is_error = bool(re.fullmatch(spec.error_status, str(item.labels.get(spec.status_label, ""))))
            if _fits(item.labels, spec.served):
                served.append(item)
            elif spec.failed_upstream_calls and is_error and _fits(item.labels, spec.failed_upstream_calls):
                failed_calls.append(item)
        if not served:
            notes.append(f"no {spec.metric} series is reported for {policy.service}; the indicator is empty")
        else:
            notes.append(
                f"no series is measured at {policy.measured_at or 'the edge'}: the indicator is built from the "
                f"requests {policy.service} answered ({len(served)} series)"
                + (f" plus its calls that failed before reaching an upstream ({len(failed_calls)} series, "
                   "reported by the caller's proxy)" if failed_calls else "")
            )
    errors_of = [
        s for s in served if spec and re.fullmatch(spec.error_status, str(s.labels.get(spec.status_label, "")))
    ] + failed_calls
    all_steps, bad_steps = _steps(served + failed_calls), _steps(errors_of)

    samples: List[Sample] = []
    missing: List[datetime] = []
    resets: List[datetime] = []
    for moment in sorted(all_steps):
        if moment >= decision:
            continue
        total, was_reset = all_steps[moment]
        bad = bad_steps.get(moment, (0, False))[0]
        if was_reset:
            resets.append(moment)
        if total is None or bad is None:
            missing.append(moment)
            continue
        samples.append((moment, int(total), int(bad)))
    first_sample = min(all_steps) if all_steps else None
    gaps = [m for m in missing if m != first_sample]
    if gaps:
        notes.append(f"{len(gaps)} step(s) with no sample at {_when(gaps)}: reported as no data, never as zero")
    if resets:
        notes.append(f"counter reset at {_when(resets)}: the counter restarted, the increase is counted from zero")
    for rule in policy.exclusions:
        if rule.enabled:
            notes.append(f"exclusion {rule.id} ({rule.describe()}) is not applied: the series carry no such flag")

    valid = sum(s[1] for s in samples)
    errors = sum(s[2] for s in samples)
    burn = burn_of(errors, valid, policy.budget)
    exclusions = tuple(
        ExclusionCount(
            rule_id=rule.id, description=rule.describe(), enabled=rule.enabled, matched=0, matched_errors=0, removed=0,
            removed_errors=0, removed_only_by_this=0, valid_without=valid, errors_without=errors,
            error_rate_without=rate_of(errors, valid), burn_without=burn,
        )
        for rule in policy.exclusions
    )
    tiers = ladder(
        samples, policy.tiers, decision, dataset.window.start, dataset.window.end, policy.budget,
        policy.long_window_history, policy.comparison,
        min_requests=policy.min_window_requests,
        sample_step=policy.timeline_bucket if policy.long_window_history == "covered_v1" else None,
    )
    shown_from = decision - policy.timeline_span
    timeline = tuple(
        Bucket(moment, good_and_bad, bad, 0, rate_of(bad, good_and_bad), burn_of(bad, good_and_bad, policy.budget))
        for moment, good_and_bad, bad in samples if moment >= shown_from
    )
    return SloReport(
        dataset_id=dataset.dataset_id, service=policy.service, measured_at=policy.measured_at,
        objective=policy.objective, budget=policy.budget, window_start=dataset.window.start,
        window_end=dataset.window.end, decision_time=decision, total_rows=valid, raw_errors=errors,
        raw_error_rate=rate_of(errors, valid), unclassified=0, excluded=0, exclusions=exclusions, valid=valid,
        errors=errors, error_rate=rate_of(errors, valid), burn=burn, comparison=policy.comparison,
        long_window_history=policy.long_window_history, tiers=tiers, alert=alert_of(tiers), timeline=timeline,
        basis="series", notes=tuple(notes), no_data_steps=len(gaps), counter_resets=len(resets),
        error_budget=budget_for(errors, valid, policy, dataset, decision),
        impact=impact_of((), "series", valid, errors, policy.budget),
    )


def measure(
    metrics: MetricsQuery, policy: SloPolicy, dataset: DatasetInfo, as_of: Optional[datetime] = None
) -> SloReport:
    rows = metrics.requests(dataset.dataset_id, dataset.window)
    series = () if rows else metrics.all_series(dataset.dataset_id, dataset.window)
    return measure_observations(rows, series, policy, dataset, as_of)


def measure_observations(
    rows: Sequence[RequestObservation], series: Sequence[MetricSeries], policy: SloPolicy,
    dataset: DatasetInfo, as_of: Optional[datetime] = None,
) -> SloReport:
    if not rows and any(item.kind == "counter" for item in series):
        return from_series(series, policy, dataset, as_of)
    return evaluate(rows, policy, dataset, as_of=as_of)


# --- latency ------------------------------------------------------------------------------

@dataclass(frozen=True)
class LatencyReport:
    threshold: str
    objective: object
    measured_on: Tuple[str, ...]      # what the histogram covers, e.g. one route
    requests: int
    slow: int
    slow_share: object
    tiers: Tuple[TierResult, ...]
    alert: Alert
    notes: Tuple[str, ...]


def latency_from_series(
    series: Sequence[MetricSeries], policy: SloPolicy, dataset: DatasetInfo, as_of: Optional[datetime] = None,
) -> Optional[LatencyReport]:
    spec = policy.latency
    if spec is None:
        return None
    tiers = spec.tiers
    decision = as_of or dataset.decision_time
    buckets = [
        s for s in series
        if s.name == spec.metric and s.kind == "counter" and spec.bucket_label in s.labels and _fits(s.labels, spec.match)
    ]
    fast = [s for s in buckets if s.labels[spec.bucket_label] == spec.threshold]
    everything = [s for s in buckets if s.labels[spec.bucket_label] == spec.total_bucket]
    if not fast or not everything:
        return None
    notes: List[str] = []
    matched_on = {key for key, _ in spec.match} | {spec.bucket_label}
    covered = sorted({f"{k}={v}" for s in everything for k, v in s.labels.items() if k not in matched_on})
    if covered:
        notes.append("the histogram covers only " + ", ".join(covered) + "; nothing is known about the rest")
    fast_steps, all_steps = summed(fast), summed(everything)
    samples: List[Sample] = []
    clamped = 0
    owed = 0   # buckets are scraped separately and can disagree by a few requests either way
    for moment in sorted(all_steps):
        total, fast_count = all_steps[moment][0], fast_steps.get(moment, (None, False))[0]
        if moment >= decision or total is None or fast_count is None:
            continue
        slow = total - fast_count + owed
        if slow < 0:
            # Never a negative count. The shortfall is carried to the next step, so that
            # holding a step at zero does not add slow requests that never happened.
            clamped += 1
            owed, slow = slow, 0
        else:
            owed = 0
        samples.append((moment, int(total), int(slow)))
    if clamped:
        notes.append(
            f"inconsistent histogram in {clamped} step(s): the {spec.threshold} bucket exceeded the total; "
            "the slow count is held at zero there and the difference is taken off the following steps"
        )
    results = ladder(
        samples, tiers, decision, dataset.window.start, dataset.window.end, spec.budget,
        policy.long_window_history, policy.comparison,
        min_requests=policy.min_window_requests,
        sample_step=policy.timeline_bucket if policy.long_window_history == "covered_v1" else None,
    )
    longest = max((t.long for t in tiers), default=None)
    recent = [s for s in samples if longest is None or s[0] >= decision - longest]
    requests, slow_total = sum(s[1] for s in recent), sum(s[2] for s in recent)
    return LatencyReport(
        spec.threshold, spec.objective, tuple(covered), requests, slow_total, rate_of(slow_total, requests),
        results, alert_of(results), tuple(notes),
    )
