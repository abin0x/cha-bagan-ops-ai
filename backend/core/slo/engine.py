"""The service level indicator, its exclusions and the multi-window burn ladder.

A pure function of (observations, policy, dataset): the same stored telemetry can be
re-evaluated under a changed objective without reading it again.

Pipeline: classify each request against every rule -> drop the excluded ones ->
count -> burn rate -> ladder.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Tuple

from core.domain.dataset import DatasetInfo
from core.domain.events import require_aware
from core.domain.telemetry import RequestObservation
from core.slo.budget import ErrorBudget, error_budget
from core.slo.impact import Impact, RouteImpact, impact_of
from core.slo.policy import SloPolicy, Tier

GOOD, BAD = "success", "error"


@dataclass(frozen=True)
class Burn:
    """A burn rate, or the reason there is none.

    status: ok | no_requests (nothing to divide by) | no_budget (objective of 100%)
    """

    value: Optional[Fraction]
    status: str

    @property
    def defined(self) -> bool:
        return self.value is not None


def burn_of(errors: int, valid: int, budget: Fraction) -> Burn:
    if valid == 0:
        return Burn(None, "no_requests")
    if budget == 0:
        return Burn(None, "no_budget")
    return Burn(Fraction(errors, valid) / budget, "ok")


def rate_of(errors: int, valid: int) -> Optional[Fraction]:
    return Fraction(errors, valid) if valid else None


@dataclass(frozen=True)
class ExclusionCount:
    rule_id: str
    description: str
    enabled: bool
    matched: int               # requests the rule's condition is true for
    matched_errors: int
    removed: int               # requests it takes out of the indicator (0 when disabled)
    removed_errors: int
    removed_only_by_this: int  # removed by this rule and by no other
    valid_without: int         # the indicator with this rule switched off, the others unchanged
    errors_without: int
    error_rate_without: Optional[Fraction]
    burn_without: Burn


@dataclass(frozen=True)
class WindowBurn:
    """Burn over one window that ends at the decision time."""

    length: timedelta
    covered: timedelta                         # how much of the window the telemetry covers
    coverage: Fraction
    valid: int
    errors: int
    burn_observed: Optional[Fraction]          # rate of the data that exists
    burn_clean_prior: Optional[Fraction]       # uncovered part taken as error-free
    decisive: Burn                             # the reading the policy decides on


@dataclass(frozen=True)
class TierResult:
    tier: int
    factor: Fraction
    action: str
    comparison: str
    long: WindowBurn
    short: WindowBurn
    state: str  # firing | quiet | no_data | undefined


@dataclass(frozen=True)
class Alert:
    """What the firing tiers add up to. A page needs a firing tier whose action is "page";
    firing tiers with the action "ticket" are recorded and shown, and wake no one."""

    route: str                        # page | ticket | none
    page_tiers: Tuple[int, ...]
    ticket_tiers: Tuple[int, ...]
    undecided_tiers: Tuple[int, ...]  # tiers with no data or an undefined burn


def alert_of(tiers: Sequence[TierResult]) -> Alert:
    page = tuple(t.tier for t in tiers if t.state == "firing" and t.action == "page")
    ticket = tuple(t.tier for t in tiers if t.state == "firing" and t.action != "page")
    undecided = tuple(t.tier for t in tiers if t.state in ("no_data", "undefined"))
    return Alert("page" if page else "ticket" if ticket else "none", page, ticket, undecided)


@dataclass(frozen=True)
class Bucket:
    start: datetime
    valid: int
    errors: int
    excluded: int
    error_rate: Optional[Fraction]
    burn: Burn


@dataclass(frozen=True)
class SloReport:
    dataset_id: str
    service: str
    measured_at: str
    objective: Fraction
    budget: Fraction
    window_start: datetime
    window_end: datetime
    decision_time: datetime
    total_rows: int
    raw_errors: int
    raw_error_rate: Optional[Fraction]
    unclassified: int                 # outcomes that are neither success nor error
    excluded: int
    exclusions: Tuple[ExclusionCount, ...]
    valid: int
    errors: int
    error_rate: Optional[Fraction]
    burn: Burn
    comparison: str
    long_window_history: str
    tiers: Tuple[TierResult, ...]
    alert: Alert
    timeline: Tuple[Bucket, ...]
    basis: str = "request_rows"       # request_rows | series
    notes: Tuple[str, ...] = ()       # readings and limits a reader must know about
    no_data_steps: int = 0            # steps with no sample; never counted as zero
    counter_resets: int = 0
    error_budget: Optional[ErrorBudget] = None
    impact: Optional[Impact] = None


def observed_span(dataset: DatasetInfo, decision: datetime) -> timedelta:
    """How much telemetry time lies before the decision time."""
    return max(min(decision, dataset.window.end) - dataset.window.start, timedelta(0))


def budget_for(errors: int, valid: int, policy: SloPolicy, dataset: DatasetInfo, decision: datetime) -> ErrorBudget:
    return error_budget(
        errors, valid, policy.budget, observed_span(dataset, decision), policy.budget_window,
        policy.opening_budget_spent,
    )


# One sample: (moment, valid requests, failed requests) for that moment or step.
Sample = Tuple[datetime, int, int]


def _window(
    samples: Sequence[Sample], length: timedelta, decision: datetime,
    data_start: datetime, data_end: datetime, budget: Fraction, history: str,
    min_requests: int, sample_step: Optional[timedelta],
) -> WindowBurn:
    start = decision - length
    valid = errors = 0
    occupied = set()
    for moment, good_and_bad, bad in samples:
        if start <= moment < decision:
            valid += good_and_bad
            errors += bad
            if sample_step:
                occupied.add((moment - start) // sample_step)
    covered = max(min(decision, data_end) - max(start, data_start), timedelta(0))
    if history == "covered_v1" and sample_step:
        covered = min(covered, len(occupied) * sample_step)
    coverage = Fraction(covered // timedelta(microseconds=1), length // timedelta(microseconds=1))
    observed = burn_of(errors, valid, budget)
    clean = observed.value * coverage if observed.defined else None
    if history == "clean_prior" and observed.defined:
        decisive = Burn(clean, "ok")
    elif history == "covered_v1" and coverage < 1:
        decisive = Burn(None, "insufficient_coverage")
    elif history == "covered_v1" and valid < min_requests:
        decisive = Burn(None, "low_traffic")
    else:
        decisive = observed
    return WindowBurn(length, covered, coverage, valid, errors, observed.value, clean, decisive)


def ladder(
    samples: Sequence[Sample], tiers: Sequence[Tier], decision: datetime, data_start: datetime,
    data_end: datetime, budget: Fraction, history: str, comparison: str,
    *, min_requests: int = 20, sample_step: Optional[timedelta] = None,
) -> Tuple[TierResult, ...]:
    """Each tier is judged on its own two windows."""
    return tuple(
        _tier(
            tier,
            _window(samples, tier.long, decision, data_start, data_end, budget, history, min_requests, sample_step),
            _window(samples, tier.short, decision, data_start, data_end, budget, history, min_requests, sample_step),
            comparison,
        )
        for tier in tiers
    )


def _compare(value: Fraction, factor: Fraction, comparison: str) -> bool:
    return value > factor if comparison == ">" else value >= factor


def _tier(tier: Tier, long: WindowBurn, short: WindowBurn, comparison: str) -> TierResult:
    statuses = {long.decisive.status, short.decisive.status}
    if statuses & {"no_requests", "insufficient_coverage", "low_traffic"}:
        state = "no_data"
    elif "no_budget" in statuses:
        state = "undefined"
    else:
        both = _compare(long.decisive.value, tier.factor, comparison) and _compare(
            short.decisive.value, tier.factor, comparison
        )
        state = "firing" if both else "quiet"
    return TierResult(tier.tier, tier.factor, tier.action, comparison, long, short, state)


def evaluate(
    observations: Sequence[RequestObservation], policy: SloPolicy, dataset: DatasetInfo,
    as_of: Optional[datetime] = None,
) -> SloReport:
    """Evaluate at the dataset's decision time, or at `as_of` to see what was known then.
    Only requests before that moment are used."""
    decision = require_aware(as_of, "as_of") if as_of is not None else dataset.decision_time
    data_start, data_end = dataset.window.start, dataset.window.end
    rules = policy.exclusions
    enabled = [index for index, rule in enumerate(rules) if rule.enabled]

    # Filter 1: classify. One entry per distinct (rule matches, outcome); rows are never
    # merged by content, so identical requests in the same second all count.
    classes: Counter = Counter()
    kept: Dict[datetime, List[int]] = {}
    bucket_counts: Dict[int, List[int]] = {}
    # (service, route) -> [user-visible requests, their failures, excluded, excluded failures]
    route_counts: Dict[Tuple[str, str], List[int]] = {}
    bucket_seconds = policy.timeline_bucket.total_seconds()
    for row in observations:
        if row.timestamp >= decision:
            continue
        matches = tuple(rule.matches(row) for rule in rules)
        classes[(matches, row.outcome)] += 1
        index = int((row.timestamp - data_start).total_seconds() // bucket_seconds)
        counts = bucket_counts.setdefault(index, [0, 0, 0])
        per_route = route_counts.setdefault((row.service, row.route), [0, 0, 0, 0])
        if any(matches[i] for i in enabled):
            counts[2] += 1
            per_route[2] += 1
            per_route[3] += row.outcome == BAD
        elif row.outcome in (GOOD, BAD):
            moment = kept.setdefault(row.timestamp, [0, 0])
            moment[0] += 1
            moment[1] += row.outcome == BAD
            counts[0] += 1
            counts[1] += row.outcome == BAD
            per_route[0] += 1
            per_route[1] += row.outcome == BAD

    # Filter 2: count, with every rule on, and with each rule in turn switched off.
    def indicator(active: Sequence[int]) -> Tuple[int, int]:
        valid = errors = 0
        for (matches, outcome), count in classes.items():
            if any(matches[i] for i in active) or outcome not in (GOOD, BAD):
                continue
            valid += count
            errors += count if outcome == BAD else 0
        return valid, errors

    total = sum(classes.values())
    raw_errors = sum(count for (_, outcome), count in classes.items() if outcome == BAD)
    unclassified = sum(count for (_, outcome), count in classes.items() if outcome not in (GOOD, BAD))
    valid, errors = indicator(enabled)
    excluded = sum(count for (matches, _), count in classes.items() if any(matches[i] for i in enabled))

    exclusion_counts = []
    for index, rule in enumerate(rules):
        matched = sum(c for (m, _), c in classes.items() if m[index])
        matched_errors = sum(c for (m, o), c in classes.items() if m[index] and o == BAD)
        others = [i for i in enabled if i != index]
        only = sum(c for (m, _), c in classes.items() if m[index] and not any(m[i] for i in others))
        valid_without, errors_without = indicator(others)
        exclusion_counts.append(
            ExclusionCount(
                rule_id=rule.id,
                description=rule.describe(),
                enabled=rule.enabled,
                matched=matched,
                matched_errors=matched_errors,
                removed=matched if rule.enabled else 0,
                removed_errors=matched_errors if rule.enabled else 0,
                removed_only_by_this=only if rule.enabled else 0,
                valid_without=valid_without,
                errors_without=errors_without,
                error_rate_without=rate_of(errors_without, valid_without),
                burn_without=burn_of(errors_without, valid_without, policy.budget),
            )
        )

    # Filter 3: the ladder.
    samples = [(moment, counts[0], counts[1]) for moment, counts in kept.items()]
    tiers = ladder(
        samples, policy.tiers, decision, data_start, data_end, policy.budget, policy.long_window_history,
        policy.comparison, min_requests=policy.min_window_requests,
    )

    timeline = tuple(
        Bucket(
            start=data_start + index * policy.timeline_bucket,
            valid=counts[0],
            errors=counts[1],
            excluded=counts[2],
            error_rate=rate_of(counts[1], counts[0]),
            burn=burn_of(counts[1], counts[0], policy.budget),
        )
        for index, counts in sorted(bucket_counts.items())
    )

    return SloReport(
        dataset_id=dataset.dataset_id,
        service=policy.service,
        measured_at=policy.measured_at,
        objective=policy.objective,
        budget=policy.budget,
        window_start=data_start,
        window_end=data_end,
        decision_time=decision,
        total_rows=total,
        raw_errors=raw_errors,
        raw_error_rate=rate_of(raw_errors, total),
        unclassified=unclassified,
        excluded=excluded,
        exclusions=tuple(exclusion_counts),
        valid=valid,
        errors=errors,
        error_rate=rate_of(errors, valid),
        burn=burn_of(errors, valid, policy.budget),
        comparison=policy.comparison,
        long_window_history=policy.long_window_history,
        tiers=tiers,
        alert=alert_of(tiers),
        timeline=timeline,
        error_budget=budget_for(errors, valid, policy, dataset, decision),
        impact=impact_of(
            [RouteImpact(service, route, *counts) for (service, route), counts in route_counts.items()],
            "request_rows", valid, errors, policy.budget,
        ),
    )
