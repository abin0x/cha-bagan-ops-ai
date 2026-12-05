"""Severity from impact. Log volume plays no part.

Which fact gives which level is configuration (core.decision.severity_rules). With no
failed requests, or with failures inside the objective and no failure mechanism in
sight, there is no severity and no incident. "Unattributed" is a separate flag.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from core.attribution.engine import Attribution
from core.decision.severity_rules import DEFAULT_RULES, SeverityRules
from core.slo.engine import Alert, TierResult

NO_INCIDENT = {
    "NO_FAILURE": "no failed requests",
    "WITHIN_OBJECTIVE": "failed requests are inside the objective: no tier is firing and no failure mechanism is visible",
}


@dataclass(frozen=True)
class Severity:
    level: Optional[str]
    reasons: Tuple[str, ...]
    unattributed: bool
    incident: bool = False


def _tiers_text(numbers: Sequence[int], ladder: Sequence[TierResult]) -> str:
    """tier 1 (threshold 14.4×): the threshold is named when the tier results are given."""
    factors = {t.tier: t.factor for t in ladder}
    return ", ".join(
        f"tier {n} (threshold {float(factors[n]):g}×)" if n in factors else f"tier {n}" for n in numbers
    )


def severity_of(
    alert: Alert, attribution: Attribution, rules: Optional[SeverityRules] = None,
    latency_alert: Optional[Alert] = None, ladder: Sequence[TierResult] = (),
) -> Severity:
    rules = rules or DEFAULT_RULES
    if attribution.status in NO_INCIDENT:
        return Severity(None, (NO_INCIDENT[attribution.status],), False, False)
    unattributed = attribution.status in ("UNATTRIBUTED", "NEEDS_REVIEW")
    cause = attribution.cause
    facts: Dict[str, str] = {}
    if alert.route == "page":
        facts["page_tier_firing"] = "paging tier firing: " + _tiers_text(alert.page_tiers, ladder)
    if alert.route == "ticket":
        facts["ticket_tier_firing"] = "ticket tier firing: " + _tiers_text(alert.ticket_tiers, ladder)
    if latency_alert is not None and latency_alert.route != "none":
        tiers = latency_alert.page_tiers + latency_alert.ticket_tiers
        facts["latency_tier_firing"] = "latency tier firing: " + ", ".join(f"tier {t}" for t in tiers)
    if cause is not None and cause.kind == "workload":
        radius = attribution.blast_radius
        share = f"{radius.affected} of {radius.total} {radius.unit}" if radius else "part of the fleet"
        facts["workload_down"] = f"{cause.object} is down ({share}); no page-level burn"
    if cause is not None and cause.scope == "canary":
        facts["canary_failing"] = f"canary is failing at {cause.object}; stable traffic is within its objective"
    if any(m.role == "cause" for m in attribution.mechanisms):
        facts["mechanism_active"] = "a failure mechanism is visible: " + ", ".join(
            m.id for m in attribution.mechanisms if m.role == "cause")
    facts["errors_present"] = "failed requests present, no tier firing"

    level: Optional[str] = None
    reasons: List[str] = []
    for fact, wanted in rules.rules:
        if fact not in facts:
            continue
        if level is None:
            level = wanted
        if wanted == level:
            reasons.append(facts[fact])
    if attribution.prior_remediation and not attribution.repeat_allowed:
        prior = attribution.prior_remediation
        how = {
            "worse": "made things worse", "undone_by_controller": "was undone by the GitOps controller",
            "unknown": "has an effect that cannot be measured",
        }.get(prior.outcome, "did not recover the service")
        reasons.append(f"an earlier {prior.action} {how}")
    if level is None:
        return Severity(None, ("no severity rule applies to what was found",), unattributed, False)
    return Severity(level, tuple(reasons), unattributed, True)
