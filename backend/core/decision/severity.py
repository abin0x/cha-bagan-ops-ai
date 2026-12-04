"""Severity from impact. Log volume plays no part.

    SEV-1  a paging tier is firing
    SEV-2  a ticket tier is firing, or part of the fleet is down, or a canary is failing,
           even when no error budget is burning
    SEV-3  failures exist but nothing above applies
    none   no failures

"Unattributed" is a separate flag, not a severity.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

from core.attribution.engine import Attribution
from core.slo.engine import Alert


@dataclass(frozen=True)
class Severity:
    level: Optional[str]
    reasons: Tuple[str, ...]
    unattributed: bool


def severity_of(alert: Alert, attribution: Attribution) -> Severity:
    unattributed = attribution.status in ("UNATTRIBUTED", "NEEDS_REVIEW")
    if attribution.status == "NO_FAILURE":
        return Severity(None, ("no failed requests",), False)
    reasons: List[str] = []
    level = "SEV-3"
    cause = attribution.cause
    if alert.route == "page":
        level = "SEV-1"
        reasons.append("paging tier firing: " + ", ".join(f"tier {t}" for t in alert.page_tiers))
    else:
        if alert.route == "ticket":
            level = "SEV-2"
            reasons.append("ticket tier firing: " + ", ".join(f"tier {t}" for t in alert.ticket_tiers))
        if cause is not None and cause.kind == "workload":
            level = "SEV-2"
            radius = attribution.blast_radius
            share = f"{radius.affected} of {radius.total} {radius.unit}" if radius else "part of the fleet"
            reasons.append(f"{cause.object} is down ({share}); no page-level burn")
        if cause is not None and cause.scope == "canary":
            level = "SEV-2"
            reasons.append(f"canary is failing at {cause.object}; stable traffic is within its objective")
    if attribution.prior_remediation and not attribution.repeat_allowed:
        reasons.append(f"an earlier {attribution.prior_remediation.action} did not recover the service")
    if not reasons:
        reasons.append("failed requests present, no tier firing")
    return Severity(level, tuple(reasons), unattributed)
