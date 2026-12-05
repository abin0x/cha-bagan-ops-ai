"""The SLO policy: objective, exclusion rules and the burn-rate ladder.

Everything here comes from configuration. Numbers are held as exact fractions so that
a burn rate sitting exactly on a tier factor compares the same way on every machine.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import timedelta
from fractions import Fraction
from typing import Any, Mapping, Optional, Tuple

from core.domain.telemetry import RequestObservation

COMPARISONS = (">=", ">")
HISTORIES = ("observed", "clean_prior", "covered_v1")
# What a firing tier does. "page" wakes someone; "ticket" is a recorded, visible decision.
ACTIONS = ("page", "ticket")
TOP_LEVEL_KEYS = {
    "services", "edge_defaults", "exclusions", "burn_rate_ladder", "tier_comparison", "long_window_history",
    "timeline_bucket", "timeline_span", "series_indicator", "latency", "safety", "timezone", "min_window_requests",
}
MATCHABLE_FIELDS = {"is_canary", "mesh_rejected", "attempt_number", "route", "service", "outcome"}
_DURATION = re.compile(r"^(\d+)\s*([smhd])$")
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400}


class PolicyError(ValueError):
    pass


def parse_duration(raw: Any) -> timedelta:
    match = _DURATION.match(str(raw).strip())
    if not match or int(match.group(1)) == 0:
        raise PolicyError(f"not a duration: {raw!r} (write 5m, 1h, 3d)")
    return timedelta(seconds=int(match.group(1)) * _UNIT[match.group(2)])


def parse_objective(raw: Any) -> Fraction:
    if raw is None or isinstance(raw, bool):
        raise PolicyError("objective is required, as a fraction such as 0.999")
    try:
        value = Fraction(str(raw))
    except (ValueError, ZeroDivisionError) as exc:
        raise PolicyError(f"objective is not a number: {raw!r}") from exc
    if not (0 < value <= 1):
        raise PolicyError(f"objective must be above 0 and at most 1 (write 0.999 for 99.9%), got {raw!r}")
    return value


@dataclass(frozen=True)
class ExclusionRule:
    """A specification over one request: equal to a value, or greater than one."""

    id: str
    enabled: bool
    field: str
    operator: str  # "eq" or "gt"
    value: Any

    def matches(self, row: RequestObservation) -> bool:
        actual = getattr(row, self.field)
        return actual > self.value if self.operator == "gt" else actual == self.value

    def describe(self) -> str:
        return f"{self.field} {'>' if self.operator == 'gt' else '='} {str(self.value).lower()}"


@dataclass(frozen=True)
class Tier:
    tier: int
    long: timedelta
    short: timedelta
    factor: Fraction
    action: str


@dataclass(frozen=True)
class SeriesIndicator:
    """How the indicator is built when the source has counters and no request rows.

    served                 requests the service answered, by status
    failed_upstream_calls  calls the service made that failed before reaching the upstream;
                           the caller's proxy reports them and the service's own
                           destination series does not contain them
    breakdown_labels       a series carrying one of these is a part of the totals above
                           (one pod, one route) and is not added to them
    """

    metric: str
    status_label: str
    error_status: str
    served: Tuple[Tuple[str, str], ...]
    failed_upstream_calls: Tuple[Tuple[str, str], ...]
    breakdown_labels: Tuple[str, ...]


@dataclass(frozen=True)
class LatencyIndicator:
    """A request is slow when it is not in the bucket at `threshold`. The same ladder applies."""

    metric: str
    match: Tuple[Tuple[str, str], ...]
    bucket_label: str
    threshold: str
    total_bucket: str
    objective: Fraction
    tiers: Tuple["Tier", ...] = ()

    @property
    def budget(self) -> Fraction:
        return 1 - self.objective


def _matchers(raw: Any, where: str, service: str) -> Tuple[Tuple[str, str], ...]:
    if not isinstance(raw, Mapping):
        raise PolicyError(f"{where} must be a mapping of label to pattern")
    found = []
    for key, value in raw.items():
        pattern = str(value).replace("$service", re.escape(service))
        try:
            re.compile(pattern)
        except re.error as exc:
            raise PolicyError(f"{where}.{key}: not a valid pattern: {value!r}") from exc
        found.append((str(key), pattern))
    return tuple(found)


def _parse_series_indicator(raw: Any, service: str) -> Optional[SeriesIndicator]:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise PolicyError("series_indicator must be a mapping")
    unknown = set(raw) - {"metric", "status_label", "error_status", "served", "failed_upstream_calls", "breakdown_labels"}
    if unknown:
        raise PolicyError(f"unknown key(s) in series_indicator: {sorted(unknown)}")
    if not raw.get("metric") or "served" not in raw:
        raise PolicyError("series_indicator needs 'metric' and 'served'")
    error_status = str(raw.get("error_status", "5.."))
    try:
        re.compile(error_status)
    except re.error as exc:
        raise PolicyError(f"series_indicator.error_status is not a valid pattern: {error_status!r}") from exc
    breakdown = raw.get("breakdown_labels") or ()
    if isinstance(breakdown, str) or not all(isinstance(item, str) for item in breakdown):
        raise PolicyError("series_indicator.breakdown_labels must be a list of label names")
    return SeriesIndicator(
        str(raw["metric"]), str(raw.get("status_label", "response_code")), error_status,
        _matchers(raw["served"], "series_indicator.served", service),
        _matchers(raw.get("failed_upstream_calls") or {}, "series_indicator.failed_upstream_calls", service),
        tuple(breakdown),
    )


def _parse_latency(raw: Any, service: str) -> Optional[LatencyIndicator]:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise PolicyError("latency must be a mapping")
    unknown = set(raw) - {
        "metric", "match", "bucket_label", "threshold", "total_bucket", "objective", "burn_rate_ladder",
    }
    if unknown:
        raise PolicyError(f"unknown key(s) in latency: {sorted(unknown)}")
    if not raw.get("metric") or raw.get("threshold") is None:
        raise PolicyError("latency needs 'metric' and 'threshold'")
    tiers = tuple(_parse_tier(t) for t in raw.get("burn_rate_ladder") or ())
    if not tiers:
        raise PolicyError("latency.burn_rate_ladder needs at least one tier")
    return LatencyIndicator(
        str(raw["metric"]), _matchers(raw.get("match") or {}, "latency.match", service),
        str(raw.get("bucket_label", "le")), str(raw["threshold"]), str(raw.get("total_bucket", "+Inf")),
        parse_objective(raw.get("objective")), tiers,
    )


@dataclass(frozen=True)
class SloPolicy:
    service: str
    measured_at: str
    objective: Fraction
    window_days: int
    exclusions: Tuple[ExclusionRule, ...]
    tiers: Tuple[Tier, ...]
    comparison: str = ">="
    # How a window longer than the available telemetry is read:
    #   observed     the rate of the data that exists stands for the whole window
    #   clean_prior  the part with no data is taken as error-free at the same traffic
    #   covered_v1   require full coverage and minimum traffic in each window
    long_window_history: str = "observed"
    timeline_bucket: timedelta = timedelta(minutes=1)
    # A source with days of samples shows only this much of them as a timeline.
    timeline_span: timedelta = timedelta(hours=2)
    series_indicator: Optional[SeriesIndicator] = None
    latency: Optional[LatencyIndicator] = None
    min_window_requests: int = 20
    # Share of the window's error budget already spent when the telemetry starts. Declared,
    # because minutes of telemetry cannot show what the rest of the month spent.
    opening_budget_spent: Fraction = Fraction(0)

    @property
    def budget(self) -> Fraction:
        return 1 - self.objective

    @property
    def budget_window(self) -> timedelta:
        return timedelta(days=self.window_days)

    def with_objective(self, raw: Any) -> "SloPolicy":
        return replace(self, objective=parse_objective(raw))


def _parse_rule(raw: Any) -> ExclusionRule:
    if not isinstance(raw, Mapping) or not raw.get("id") or not isinstance(raw.get("match"), Mapping):
        raise PolicyError(f"an exclusion needs 'id' and 'match': {raw!r}")
    if len(raw["match"]) != 1:
        raise PolicyError(f"exclusion {raw['id']!r}: 'match' takes exactly one condition")
    (key, value), = raw["match"].items()
    field, operator = (key[:-3], "gt") if key.endswith("_gt") else (key, "eq")
    if field not in MATCHABLE_FIELDS:
        raise PolicyError(f"exclusion {raw['id']!r}: unknown field {field!r}; known: {sorted(MATCHABLE_FIELDS)}")
    if operator == "gt" and (isinstance(value, bool) or not isinstance(value, (int, float))):
        raise PolicyError(f"exclusion {raw['id']!r}: a greater-than condition needs a number")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise PolicyError(f"exclusion {raw['id']!r}: 'enabled' must be true or false")
    return ExclusionRule(str(raw["id"]), enabled, field, operator, value)


def _parse_tier(raw: Any) -> Tier:
    if not isinstance(raw, Mapping):
        raise PolicyError(f"a ladder tier must be a mapping: {raw!r}")
    missing = {"tier", "long", "short", "factor"} - set(raw)
    if missing:
        raise PolicyError(f"ladder tier is missing {sorted(missing)}: {dict(raw)!r}")
    long, short = parse_duration(raw["long"]), parse_duration(raw["short"])
    if short >= long:
        raise PolicyError(f"tier {raw['tier']}: the short window must be shorter than the long one")
    try:
        factor = Fraction(str(raw["factor"]))
    except ValueError as exc:
        raise PolicyError(f"tier {raw['tier']}: factor is not a number") from exc
    if factor <= 0:
        raise PolicyError(f"tier {raw['tier']}: factor must be positive")
    action = str(raw.get("action", "ticket"))
    if action not in ACTIONS:
        raise PolicyError(f"tier {raw['tier']}: action must be one of {ACTIONS}, got {action!r}")
    return Tier(int(raw["tier"]), long, short, factor, action)


def parse_policy(data: Mapping[str, Any], service: Optional[str] = None) -> SloPolicy:
    """Build the policy for `service`, or for the single edge-path service when not named."""
    if not isinstance(data, Mapping):
        raise PolicyError("SLO configuration must be a mapping")
    unknown = set(data) - TOP_LEVEL_KEYS
    if unknown:
        raise PolicyError(f"unknown key(s) in SLO configuration: {sorted(unknown)}")
    services = data.get("services")
    if not isinstance(services, Mapping) or not services:
        raise PolicyError("SLO configuration needs a 'services' section")
    if service is None:
        edge = [name for name, body in services.items() if isinstance(body, Mapping) and body.get("edge_path")]
        if len(edge) != 1:
            raise PolicyError("name the service: configuration does not have exactly one edge-path service")
        service = edge[0]
    defaults = data.get("edge_defaults") or {}
    if not isinstance(defaults, Mapping):
        raise PolicyError("edge_defaults must be a mapping")
    if service not in services and not defaults:
        raise PolicyError(f"no SLO configured for service {service!r}")
    body = {**defaults, **(services.get(service) or {})}
    tiers = tuple(_parse_tier(t) for t in data.get("burn_rate_ladder") or ())
    if not tiers:
        raise PolicyError("burn_rate_ladder needs at least one tier")
    if len({t.tier for t in tiers}) != len(tiers):
        raise PolicyError("ladder tier numbers must be unique")
    rules = tuple(_parse_rule(r) for r in data.get("exclusions") or ())
    if len({r.id for r in rules}) != len(rules):
        raise PolicyError("exclusion ids must be unique")
    comparison = data.get("tier_comparison", ">=")
    if comparison not in COMPARISONS:
        raise PolicyError(f"tier_comparison must be one of {COMPARISONS}")
    history = data.get("long_window_history", "observed")
    if history not in HISTORIES:
        raise PolicyError(f"long_window_history must be one of {HISTORIES}")
    minimum = data.get("min_window_requests", 20)
    if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum < 1:
        raise PolicyError("min_window_requests must be a positive integer")
    window_days = body.get("window_days", 30)
    if isinstance(window_days, bool) or not isinstance(window_days, int) or window_days <= 0:
        raise PolicyError("window_days must be a positive whole number")
    opening = body.get("opening_budget_spent", 0)
    try:
        if isinstance(opening, bool):
            raise ValueError
        opening = Fraction(str(opening))
    except (ValueError, ZeroDivisionError) as exc:
        raise PolicyError(f"opening_budget_spent is not a number: {opening!r}") from exc
    if not (0 <= opening <= 1):
        raise PolicyError("opening_budget_spent must be between 0 and 1 (0.25 = a quarter already spent)")
    return SloPolicy(
        service=str(service),
        measured_at=str(body.get("measured_at", "")),
        objective=parse_objective(body.get("objective")),
        window_days=window_days,
        exclusions=rules,
        tiers=tuple(sorted(tiers, key=lambda t: t.tier)),
        comparison=comparison,
        long_window_history=history,
        timeline_bucket=parse_duration(data.get("timeline_bucket", "1m")),
        timeline_span=parse_duration(data.get("timeline_span", "2h")),
        series_indicator=_parse_series_indicator(data.get("series_indicator"), str(service)),
        latency=_parse_latency(data.get("latency"), str(service)),
        min_window_requests=minimum,
        opening_budget_spent=opening,
    )
