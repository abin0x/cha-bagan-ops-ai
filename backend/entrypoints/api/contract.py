"""Read paths of the suggested API (statement Section 11), at the root.

GET /services?dataset=<id>              service directory, owner, edge-path membership
GET /revisions?dataset=<id>&object=     configuration revisions with author, message and times
GET /slo[?dataset=<id>&objective=]      the SLO policy; with a dataset, its evaluation as well
GET /observations?dataset=<id>          request counts, metric series, log lines and spans

Errors use the shared body {"error", "message", "field"}. An unknown id is a 404 and is
never replaced by a valid one.
"""
from collections import Counter
from datetime import timedelta

from django.http import JsonResponse

from adapters.fixtures.part1 import UnknownDataset
from config.container import container
from core.decision.time_base import DecisionRefused
from core.domain.telemetry import TimeWindow
from core.slo.policy import PolicyError
from entrypoints.api import presenters

LOOK_BACK = timedelta(days=30)


def _error(status, code, message, field):
    return JsonResponse({"error": code, "message": message, "field": field}, status=status)


def _dataset(request):
    dataset_id = (request.GET.get("dataset") or "").strip()
    if not dataset_id:
        return None, _error(400, "invalid-field", "dataset is required; list them at /api/datasets", "dataset")
    try:
        container().metrics.describe(dataset_id)
    except UnknownDataset:
        return None, _error(404, "not-found", f"no dataset {dataset_id}", "dataset")
    return dataset_id, None


def _iso(value):
    return value.isoformat() if value is not None else None


def services(request):
    dataset_id, problem = _dataset(request)
    if problem:
        return problem
    box = container()
    environment = box.changes.environment(dataset_id)
    return JsonResponse(
        {
            "dataset_id": dataset_id,
            "edge_path": environment.get("edge_path", []),
            "declared_emergency_pattern": environment.get("declared_emergency_pattern"),
            "services": [
                {"id": entry.id, "owner": entry.owner, "edge_path": entry.edge_path}
                for entry in box.metrics.services(dataset_id)
            ],
        }
    )


def revisions(request):
    dataset_id, problem = _dataset(request)
    if problem:
        return problem
    box = container()
    info = box.metrics.describe(dataset_id)
    window = TimeWindow(info.window.start - LOOK_BACK, info.decision_time + timedelta(seconds=1))
    wanted = (request.GET.get("object") or "").strip()
    items = []
    for change in box.changes.changes(dataset_id, window):
        if change.source != "git":
            continue
        a = change.attributes
        target = f"{a.get('object_kind')}/{a.get('object_name')}" if a.get("object_name") else str(a.get("path"))
        if wanted and wanted != target:
            continue
        items.append(
            {
                "id": change.id,
                "dataset_id": dataset_id,
                "source": change.source,
                "repository": a.get("repository"),
                "path": a.get("path"),
                "object": target,
                "field": a.get("field"),
                "previous_value": a.get("previous_value"),
                "current_value": a.get("current_value"),
                "commit_sha": a.get("commit_sha"),
                "author": a.get("author"),
                "committed_at": _iso(a.get("committed_at")),
                "merged_at": _iso(a.get("merged_at")),
                "synced_at": _iso(a.get("synced_at")),
                "message": a.get("message"),
                "is_emergency": bool(a.get("is_emergency", False)),
                "time_known": change.at is not None,
            }
        )
    return JsonResponse({"dataset_id": dataset_id, "total": len(items), "revisions": items})


def slo(request):
    """The policy as configured. Read from the file on every call, so an edit shows at once."""
    box = container()
    policy = box.slo_policy()
    objective = (request.GET.get("objective") or "").strip()
    if objective:
        try:
            policy = policy.with_objective(objective)
        except PolicyError as exc:
            return _error(400, "invalid-field", str(exc), "objective")
    page_factors = [tier.factor for tier in policy.tiers if tier.action == "page"]
    body = {
        "service": policy.service,
        "measured_at": policy.measured_at,
        "objective": presenters.number(policy.objective),
        "objective_text": presenters.percent(policy.objective),
        "window_days": policy.window_days,
        "exclusions": [
            {"id": rule.id, "enabled": rule.enabled, "condition": rule.describe()} for rule in policy.exclusions
        ],
        "ladder": [
            {
                "tier": tier.tier,
                "long": presenters.span(tier.long),
                "short": presenters.span(tier.short),
                "factor": presenters.number(tier.factor, 4),
                "action": tier.action,
            }
            for tier in policy.tiers
        ],
        "tier_comparison": policy.comparison,
        "long_window_history": policy.long_window_history,
        "page_threshold": presenters.number(min(page_factors), 4) if page_factors else None,
        "evaluation": None,
    }
    if request.GET.get("dataset"):
        dataset_id, problem = _dataset(request)
        if problem:
            return problem
        try:
            body["evaluation"] = presenters.evaluation(box.evaluate_slo(dataset_id, policy=policy))
        except DecisionRefused as exc:
            return JsonResponse(
                {"error": "time-bases-differ", "message": str(exc), "automatic_action_allowed": False}, status=409
            )
    return JsonResponse(body)


def observations(request):
    dataset_id, problem = _dataset(request)
    if problem:
        return problem
    box = container()
    info = box.metrics.describe(dataset_id)
    groups = Counter()
    retries, canary, shed = Counter(), Counter(), Counter()
    rows = box.metrics.requests(dataset_id, info.window)
    for row in rows:
        key = (row.route, row.service, row.outcome)
        groups[key] += 1
        retries[key] += row.attempt_number > 1
        canary[key] += row.is_canary
        shed[key] += row.mesh_rejected
    return JsonResponse(
        {
            "dataset_id": dataset_id,
            "window": {"start": info.window.start.isoformat(), "end": info.window.end.isoformat()},
            "decision_time": info.decision_time.isoformat(),
            "request_rows": len(rows),
            "requests": [
                {
                    "route": route, "service": service, "outcome": outcome, "n": count,
                    "retry": retries[(route, service, outcome)],
                    "canary": canary[(route, service, outcome)],
                    "mesh_rejected": shed[(route, service, outcome)],
                }
                for (route, service, outcome), count in sorted(groups.items())
            ],
            "metrics": [
                {"id": s.id, "name": s.name, "labels": dict(s.labels), "kind": s.kind,
                 "value": s.points[-1][1] if s.points else None}
                for s in box.metrics.all_series(dataset_id, info.window)
            ],
            "logs": [
                {"id": l.id, "timestamp": l.timestamp.isoformat(), "service": l.service, "level": l.level,
                 "message": l.message, "trace_id": l.trace_id, **dict(l.attributes)}
                for l in box.logs.logs(dataset_id, info.window)
            ],
            "spans": [
                {"id": s.id, "trace_id": s.trace_id, "span_id": s.span_id, "parent_span_id": s.parent_span_id,
                 "service": s.service, "span_kind": s.kind, "status_code": s.status, "attributes": dict(s.attributes)}
                for s in box.traces.spans(dataset_id, info.window)
            ],
        }
    )
