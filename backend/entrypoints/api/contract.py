"""Read paths of the suggested API (statement Section 11), at the root.

GET /services?dataset=<id>              service directory, owner, edge-path membership
GET /revisions?dataset=<id>&object=     configuration revisions with author, message and times

Errors use the shared body {"error", "message", "field"}. An unknown id is a 404 and is
never replaced by a valid one.
"""
from datetime import timedelta

from django.http import JsonResponse

from adapters.fixtures.part1 import UnknownDataset
from config.container import container
from core.domain.telemetry import TimeWindow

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
        target = f"{a.get('object_kind')}/{a.get('object_name')}"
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
            }
        )
    return JsonResponse({"dataset_id": dataset_id, "total": len(items), "revisions": items})
