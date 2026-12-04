"""Turns a report into plain values for JSON and for the page.

Every figure is computed in the core. This module only formats: the page and any
client receive numbers and ready-made text, and calculate nothing themselves.
"""
from __future__ import annotations

from datetime import timedelta
from fractions import Fraction
from typing import Any, Dict, Optional

from core.slo.engine import Burn, SloReport, WindowBurn
from core.usecases.slo import SloEvaluation

BURN_STATUS_TEXT = {
    "no_requests": "undefined: no requests in the window",
    "no_budget": "undefined: an objective of 100% leaves no error budget",
}
ALERT_TEXT = {
    "page": "Page: a tier whose action is page is firing",
    "ticket": "Ticket: tiers are firing, none of them pages. Recorded, nobody is paged",
    "none": "No tier is firing",
}
HISTORY_TEXT = {
    "observed": "the rate of the telemetry that exists stands for the whole window",
    "clean_prior": "the part of the window with no telemetry is taken as error-free at the same traffic",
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


def report(value: SloReport) -> Dict[str, Any]:
    return {
        "dataset_id": value.dataset_id,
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
        "indicator": {
            "valid": value.valid,
            "errors": value.errors,
            "excluded": value.excluded,
            "error_rate": number(value.error_rate),
            "error_rate_text": percent(value.error_rate),
            "burn": burn(value.burn),
        },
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
            "firing": [tier.tier for tier in value.tiers if tier.state == "firing"],
            "alert": {
                "route": value.alert.route,
                "page_tiers": list(value.alert.page_tiers),
                "ticket_tiers": list(value.alert.ticket_tiers),
                "undecided_tiers": list(value.alert.undecided_tiers),
                "text": ALERT_TEXT[value.alert.route],
            },
            "tiers": [
                {
                    "tier": tier.tier,
                    "factor": number(tier.factor, 4),
                    "factor_text": times(tier.factor),
                    "action": tier.action,
                    "state": tier.state,
                    "long": window(tier.long),
                    "short": window(tier.short),
                }
                for tier in value.tiers
            ],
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
