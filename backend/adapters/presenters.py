"""Turns reports into plain values for persisted snapshots and the operator API.

Every figure is computed in the core. This module only formats: the page and any
client receive numbers and ready-made text, and calculate nothing themselves.
"""
from __future__ import annotations

from datetime import timedelta
from fractions import Fraction
from typing import Any, Dict, Optional

from core.slo.engine import Burn, SloReport, TierResult, WindowBurn
from core.usecases.slo import SloEvaluation

BURN_STATUS_TEXT = {
    "no_requests": "undefined: no requests in the window",
    "no_budget": "undefined: an objective of 100% leaves no error budget",
    "insufficient_coverage": "unknown: incomplete telemetry coverage",
    "low_traffic": "unknown: too few eligible requests",
}
ALERT_TEXT = {
    "page": "Page: a tier whose action is page is firing",
    "ticket": "Ticket: tiers are firing, none of them pages. Recorded, nobody is paged",
    "none": "No tier is firing",
}
HISTORY_TEXT = {
    "observed": "the rate of the telemetry that exists stands for the whole window",
    "clean_prior": "the part of the window with no telemetry is taken as error-free at the same traffic",
    "covered_v1": "each window requires complete coverage and a minimum number of eligible requests",
}


def number(value: Optional[Fraction], digits: int = 6) -> Optional[float]:
    return None if value is None else round(float(value), digits)


def percent(value: Optional[Fraction]) -> str:
    if value is None:
        return "undefined"
    return f"{float(value * 100):.3f}".rstrip("0").rstrip(".") + "%"


def times(value: Optional[Fraction]) -> str:
    if value is None:
        return "undefined"
    return f"{float(value):.2f}".rstrip("0").rstrip(".") + "×"


def span(value: timedelta) -> str:
    seconds = int(value.total_seconds())
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size and seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def burn(value: Burn) -> Dict[str, Any]:
    return {
        "value": number(value.value, 4),
        "status": value.status,
        "text": times(value.value) if value.defined else BURN_STATUS_TEXT[value.status],
    }


def window(value: WindowBurn) -> Dict[str, Any]:
    return {
        "length": span(value.length),
        "covered": span(value.covered),
        "coverage": number(value.coverage),
        "coverage_text": percent(value.coverage),
        "valid": value.valid,
        "errors": value.errors,
        "burn_observed": number(value.burn_observed, 4),
        "burn_observed_text": times(value.burn_observed),
        "burn_clean_prior": number(value.burn_clean_prior, 4),
        "burn_clean_prior_text": times(value.burn_clean_prior),
        "decisive": burn(value.decisive),
    }


def tier(value: TierResult) -> Dict[str, Any]:
    return {
        "tier": value.tier,
        "factor": number(value.factor, 4),
        "factor_text": times(value.factor),
        "action": value.action,
        "state": value.state,
        "long": window(value.long),
        "short": window(value.short),
    }


def latency(value) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    return {
        "threshold_ms": value.threshold,
        "objective": number(value.objective),
        "objective_text": percent(value.objective),
        "measured_on": list(value.measured_on),
        "requests": value.requests,
        "slow": value.slow,
        "slow_share": number(value.slow_share),
        "slow_share_text": percent(value.slow_share),
        "alert": {"route": value.alert.route, "text": ALERT_TEXT[value.alert.route]},
        "firing": [item.tier for item in value.tiers if item.state == "firing"],
        "tiers": [tier(item) for item in value.tiers],
        "notes": list(value.notes),
    }


def duration(value: Optional[timedelta]) -> Optional[str]:
    """A rough length for reading: 4h 59m, 2d 2h, 42d."""
    if value is None:
        return None
    minutes = int(value.total_seconds() // 60)
    days, rest = divmod(minutes, 1440)
    hours, minutes = divmod(rest, 60)
    if days >= 7:
        return f"{days}d"
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def error_budget(value) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    defined = value.status == "ok"
    if not defined:
        left = BURN_STATUS_TEXT["no_budget"]
    elif value.exhausted:
        left = "exhausted"
    elif value.time_left is None:
        left = "nothing is burning it"
    else:
        left = f"runs out in about {duration(value.time_left)} at the current burn"
    return {
        "status": value.status,
        "window": span(value.window),
        "allowed_error_rate": number(value.allowed_error_rate),
        "allowed_error_rate_text": percent(value.allowed_error_rate),
        "observed": span(value.observed) if value.observed else "0s",
        "opening_spent": number(value.opening_spent),
        "opening_spent_text": percent(value.opening_spent),
        "spent": number(value.spent),
        "spent_text": percent(value.spent) if defined else BURN_STATUS_TEXT["no_budget"],
        "remaining": number(value.remaining),
        "remaining_text": percent(value.remaining) if defined else BURN_STATUS_TEXT["no_budget"],
        "exhausted": value.exhausted,
        "allowed_failures": value.allowed_failures,
        "time_left_seconds": None if value.time_left is None else int(value.time_left.total_seconds()),
        "time_left_text": left,
        "basis_text": (
            f"spent by the failures in {span(value.observed) if value.observed else 'no'} of telemetry, as a share "
            f"of the {span(value.window)} budget; the {percent(value.opening_spent)} spent before the telemetry "
            "starts is declared in slo.yaml (opening_budget_spent), not measured"
        ),
    }


def _users_text(value) -> str:
    if value.users is not None:
        return f"{value.users} users saw a failure"
    if not value.errors:
        return "no user-visible failures"
    return (f"unknown: the request rows carry no user or session id; {value.errors:,} user-visible failed "
            "requests is the most users who can have seen one")


def affected_set(value) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    notes = []
    if value.basis == "series":
        notes.append("the source has counters only: they carry no per-request route, so there is no route list")
    return {
        "basis": value.basis,
        "allowed_error_rate_text": percent(value.allowed_error_rate),
        "rule": (f"a service or route is affected when its user-visible error rate is above "
                 f"{percent(value.allowed_error_rate)}, the rate the objective allows"),
        "requests": value.requests,
        "errors": value.errors,
        "error_rate_text": percent(value.error_rate),
        "users": value.users,
        "users_text": _users_text(value),
        "affected_services": [item.service for item in value.affected_services],
        "affected_routes": [{"service": item.service, "route": item.route} for item in value.affected_routes],
        "services": [
            {"service": item.service, "affected": item.affected, "requests": item.requests, "errors": item.errors,
             "error_rate": number(item.error_rate), "error_rate_text": percent(item.error_rate),
             "excluded": item.excluded, "excluded_errors": item.excluded_errors,
             "affected_routes": list(item.affected_routes)}
            for item in value.services
        ],
        "routes": [
            {"service": item.service, "route": item.route, "affected": item.affected, "requests": item.requests,
             "errors": item.errors, "error_rate": number(item.error_rate),
             "error_rate_text": percent(item.error_rate), "excluded": item.excluded,
             "excluded_errors": item.excluded_errors}
            for item in value.routes
        ],
        "notes": notes,
    }


def indicator(value: SloReport) -> Dict[str, Any]:
    return {
        "valid": value.valid,
        "errors": value.errors,
        "excluded": value.excluded,
        "error_rate": number(value.error_rate),
        "error_rate_text": percent(value.error_rate),
        "burn": burn(value.burn),
    }


def report(value: SloReport) -> Dict[str, Any]:
    return {
        "dataset_id": value.dataset_id,
        "basis": value.basis,
        "notes": list(value.notes),
        "no_data_steps": value.no_data_steps,
        "counter_resets": value.counter_resets,
        "service": value.service,
        "measured_at": value.measured_at,
        "objective": number(value.objective),
        "objective_text": percent(value.objective),
        "budget_text": percent(value.budget),
        "window": {"start": value.window_start.isoformat(), "end": value.window_end.isoformat()},
        "decision_time": value.decision_time.isoformat(),
        "raw": {
            "requests": value.total_rows,
            "errors": value.raw_errors,
            "error_rate": number(value.raw_error_rate),
            "error_rate_text": percent(value.raw_error_rate),
            "unclassified": value.unclassified,
        },
        "indicator": indicator(value),
        "error_budget": error_budget(value.error_budget),
        "affected": affected_set(value.impact),
        "exclusions": [
            {
                "rule": item.rule_id,
                "condition": item.description,
                "enabled": item.enabled,
                "matched": item.matched,
                "matched_errors": item.matched_errors,
                "removed": item.removed,
                "removed_errors": item.removed_errors,
                "removed_only_by_this": item.removed_only_by_this,
                "without": {
                    "valid": item.valid_without,
                    "errors": item.errors_without,
                    "error_rate": number(item.error_rate_without),
                    "error_rate_text": percent(item.error_rate_without),
                    "burn": burn(item.burn_without),
                },
            }
            for item in value.exclusions
        ],
        "ladder": {
            "comparison": value.comparison,
            "long_window_history": value.long_window_history,
            "long_window_history_text": HISTORY_TEXT[value.long_window_history],
            "firing": [item.tier for item in value.tiers if item.state == "firing"],
            "alert": {
                "route": value.alert.route,
                "page_tiers": list(value.alert.page_tiers),
                "ticket_tiers": list(value.alert.ticket_tiers),
                "undecided_tiers": list(value.alert.undecided_tiers),
                "text": ALERT_TEXT[value.alert.route],
            },
            "tiers": [tier(item) for item in value.tiers],
        },
        "timeline": [
            {
                "start": bucket.start.isoformat(),
                "label": bucket.start.strftime("%H:%M"),
                "valid": bucket.valid,
                "errors": bucket.errors,
                "excluded": bucket.excluded,
                "error_rate": number(bucket.error_rate),
                "error_rate_text": percent(bucket.error_rate),
                "burn": burn(bucket.burn),
            }
            for bucket in value.timeline
        ],
    }


def evaluation(value: SloEvaluation) -> Dict[str, Any]:
    body = report(value.report)
    body["time_base"] = {
        "decision_time": value.time_base.decision_time.isoformat(),
        "platform_time": value.time_base.platform_time.isoformat(),
        "skew_seconds": value.time_base.skew.total_seconds(),
    }
    return body


BASIS_TEXT = {
    "edge_requests": "request observations at the edge name this service",
    "no_edge_observations": "on the edge path, but no request observation names it; nothing is estimated",
    "internal_metrics_only": "off the edge path: no user-facing objective, internal metrics only",
}


def service_slo(value) -> Dict[str, Any]:
    return {
        "service": value.service,
        "owner": value.owner,
        "edge_path": value.edge_path,
        "basis": value.basis,
        "basis_text": BASIS_TEXT[value.basis],
        "slo": report(value.report) if value.report is not None else None,
        "internal_metrics": [
            {
                "id": item.id,
                "name": item.name,
                "labels": dict(item.labels),
                "value": item.points[-1][1] if item.points else None,
            }
            for item in value.internal_series
        ],
    }


def _ref(value) -> Dict[str, Any]:
    return {"dataset_id": value.dataset_id, "id": value.id, "kind": value.kind}


def _delta(value) -> Dict[str, Any]:
    return {
        "change_id": value.change_id, "object": value.object, "field": value.field,
        "previous_value": value.previous_value, "current_value": value.current_value,
        "commit_sha": value.commit_sha, "author": value.author,
        "effective_at": _iso(value.effective_at), "time_known": value.effective_at is not None,
        "mechanism": value.mechanism, "source": value.source,
    }


def _iso(value) -> Optional[str]:
    return None if value is None else value.isoformat()


def attribution(value) -> Dict[str, Any]:
    cause, prior, rollback, radius = value.cause, value.prior_remediation, value.rollback_target, value.blast_radius
    return {
        "status": value.status,
        "confidence": value.confidence,
        "mechanism_confidence": value.mechanism_confidence,
        "change_status": value.change_status,
        "outcome_note": value.outcome_note,
        "cause": None if cause is None else {
            "kind": cause.kind, "object": cause.object, "mechanism": cause.mechanism, "scope": cause.scope,
            "summary": cause.summary, "fields": [_delta(d) for d in cause.fields],
        },
        "mechanisms": [
            {"id": m.id, "role": m.role, "kind": m.kind, "ongoing": m.ongoing, "first_seen": _iso(m.first_seen),
             "last_seen": _iso(m.last_seen), "failing": list(m.subjects), "evidence": [_ref(r) for r in m.evidence]}
            for m in value.mechanisms
        ],
        "candidates": [
            {"change_id": c.change_id, "source": c.source, "object": c.object, "author": c.author, "at": _iso(c.at),
             "summary": c.summary}
            for c in value.candidates
        ],
        "earlier": [
            {"mechanism": p.mechanism, "first_seen": _iso(p.first_seen), "last_seen": _iso(p.last_seen),
             "fields": [_delta(d) for d in p.fields]}
            for p in value.earlier
        ],
        "latent_risks": [{"change_id": r.change_id, "note": r.reason} for r in value.latent_risks],
        "untrusted_instructions": [
            {"ref": _ref(u.ref), "where": u.where, "excerpt": u.excerpt,
             "handling": "data only: flagged and recorded, no action follows from it"}
            for u in value.untrusted_instructions
        ],
        "notes": list(value.notes),
        "amplifiers": [_delta(d) for d in value.amplifiers],
        "ruled_out": [{"change_id": r.change_id, "reason": r.reason} for r in value.ruled_out],
        "evidence": [_ref(r) for r in value.evidence],
        "gaps": list(value.gaps),
        "question": value.question,
        "blast_radius": None if radius is None else {"affected": radius.affected, "total": radius.total, "unit": radius.unit},
        "prior_remediation": None if prior is None else {
            "action": prior.action, "target": prior.target, "applied_value": prior.applied_value,
            "at": _iso(prior.at), "outcome": prior.outcome, "actor": prior.actor,
            "error_rate_before_text": percent(prior.error_rate_before),
            "error_rate_after_text": percent(prior.error_rate_after),
        },
        "rollback_target": None if rollback is None else {"valid": rollback.valid, "reasons": list(rollback.reasons)},
        "repeat_allowed": value.repeat_allowed,
        "sources_searched": list(value.sources_searched),
    }


def amplification(value) -> Dict[str, Any]:
    return {
        "failed_attempt_rate": number(value.failed_attempt_rate),
        "failed_attempt_rate_text": percent(value.failed_attempt_rate),
        "attempts_per_failed_request": number(value.attempts_per_failed_request, 4),
        "load_amplification": number(value.load_amplification, 4),
        "load_amplification_text": times(value.load_amplification),
        "counters": {
            "attempts": value.attempts, "failed_attempts": value.failed_attempts,
            "first_attempts": value.first_attempts, "failed_first_attempts": value.failed_first_attempts,
            "retries": value.retries,
        },
    }


def _guard(value, position=None) -> Dict[str, Any]:
    body = {
        "guard": value.guard, "outcome": value.outcome, "reason": value.reason, "evidence": list(value.evidence),
        "cleared_by": value.cleared_by, "acknowledged": value.acknowledged, "details": dict(value.details),
    }
    return body if position is None else {"position": position, **body}


def safety(value, policy) -> Dict[str, Any]:
    """The safety assessment of the action a diagnosis leads to. `action.offered` is false
    for an action that was considered and may not be shown as an option."""
    subject = value.subject
    rule = policy.action(subject.action) if subject is not None else None
    return {
        "applicable": value.applicable,
        "action": None if subject is None else {
            "action": subject.action, "offered": value.offered, "target": subject.target,
            "level": rule.level if rule else None, "path": rule.path if rule else None,
            "changes": [{"field": c.field, "to_value": c.to_value, "undoes": c.undoes} for c in subject.changes],
            "plan_key": subject.plan_key,
        },
        "decision_time": None if subject is None else subject.decision_time.isoformat(),
        "rollback_target": None if value.target_check is None else _guard(value.target_check),
        "chain_run": value.chain_run,
        "guards": [_guard(result, position) for position, result in enumerate(value.results, 1)],
        "deciding_guard": value.deciding_guard,
        "clearable_holds": [result.guard for result in value.clearable_holds],
        "outcome": value.outcome,
        "status": value.status,
        "reason": value.reason,
        "error_code": value.error_code,
        "autonomy": {"configured_level": policy.level, "level": value.level, "kill_switch": value.kill_switch},
        "policy": {
            "order": list(policy.order),
            "human_recency_window_minutes": policy.recency_window.total_seconds() / 60,
            "human_recency_at_exactly_window": policy.recency_at_exactly_window,
            "emergency_pattern": policy.emergency_pattern,
        },
        "note": "An assessment only. Nothing is executed from this endpoint.",
    }


def diagnosis(value, proposal, safety=None) -> Dict[str, Any]:
    body = _diagnosis(value, proposal)
    if safety is not None:
        body["safety"] = safety
    return body


def _diagnosis(value, proposal) -> Dict[str, Any]:
    return {
        "dataset_id": value.report.dataset_id,
        "decision_time": value.time_base.decision_time.isoformat(),
        "incident": value.severity.incident,
        "severity": {
            "level": value.severity.level, "reasons": list(value.severity.reasons),
            "unattributed": value.severity.unattributed,
        },
        "indicator_basis": value.report.basis,
        "indicator_notes": list(value.report.notes),
        "firing_tiers": [item.tier for item in value.report.tiers if item.state == "firing"],
        "latency": latency(value.latency),
        "alert": {"route": value.report.alert.route, "text": ALERT_TEXT[value.report.alert.route]},
        "indicator": indicator(value.report),
        "error_budget": error_budget(value.report.error_budget),
        "affected": affected_set(value.report.impact),
        "attribution": attribution(value.attribution),
        "amplification": amplification(value.amplification),
        "proposal": proposal,
    }
