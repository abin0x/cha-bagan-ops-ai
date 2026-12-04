"""SLO endpoints and the plain indicator page.

GET /api/datasets                       datasets the metrics source can answer for
GET /api/datasets/<set>/<name>/slo      indicator, exclusions and ladder for one dataset
        ?objective=0.99                 evaluate the stored telemetry under another objective
        ?as_of=<ISO time>               what was known at an earlier moment in the window
GET /api/datasets/<set>/<name>/services one entry per service in the directory: its SLO, or its internal metrics
GET /                                   the same report as a page
"""
from datetime import datetime

from django.http import JsonResponse
from django.shortcuts import render

from adapters.fixtures.part1 import UnknownDataset
from config.container import container
from core.decision.time_base import DecisionRefused
from core.slo.policy import PolicyError
from entrypoints.api import presenters


class BadRequest(ValueError):
    pass


def _evaluate(dataset_id, params):
    box = container()
    policy = box.slo_policy()
    objective = (params.get("objective") or "").strip()
    if objective:
        try:
            policy = policy.with_objective(objective)
        except PolicyError as exc:
            raise BadRequest(str(exc)) from exc
    as_of = None
    raw = (params.get("as_of") or "").strip()
    if raw:
        try:
            as_of = datetime.fromisoformat(raw.replace(" ", "+"))  # "+" arrives as a space in a query
        except ValueError as exc:
            raise BadRequest(f"as_of is not an ISO 8601 time: {raw!r}") from exc
        if as_of.utcoffset() is None:
            raise BadRequest("as_of must carry a UTC offset")
    try:
        return box.evaluate_slo(dataset_id, policy=policy, as_of=as_of), policy
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc


def _refusal(exc):
    return {
        "error": exc.code,
        "message": str(exc),
        "automatic_action_allowed": exc.allows_automatic_action,
    }


def datasets(request):
    box = container()
    return JsonResponse({"datasets": list(box.metrics.datasets()), "clock": box.ports.clock})


def dataset_slo(request, group, name):
    try:
        result, _ = _evaluate(f"{group}/{name}", request.GET)
    except UnknownDataset:
        return JsonResponse({"error": "unknown_dataset", "message": f"no dataset {group}/{name}"}, status=404)
    except BadRequest as exc:
        return JsonResponse({"error": "bad_request", "message": str(exc)}, status=400)
    except DecisionRefused as exc:
        return JsonResponse(_refusal(exc), status=409)
    return JsonResponse(presenters.evaluation(result))


def page(request):
    box = container()
    ids = list(box.metrics.datasets())
    chosen = request.GET.get("dataset") or (ids[0] if ids else "")
    context = {
        "datasets": ids,
        "chosen": chosen,
        "objective_input": request.GET.get("objective", ""),
        "clock": box.ports.clock,
        "report": None,
        "refusal": None,
        "problem": None,
    }
    status = 200
    if chosen:
        try:
            result, policy = _evaluate(chosen, request.GET)
            context["report"] = presenters.evaluation(result)
            context["configured_objective"] = presenters.percent(box.slo_policy().objective)
            context["what_if"] = policy.objective != box.slo_policy().objective
        except UnknownDataset:
            context["problem"], status = f"No dataset named {chosen}.", 404
        except BadRequest as exc:
            context["problem"], status = str(exc), 400
        except DecisionRefused as exc:
            context["refusal"], status = _refusal(exc), 409
    return render(request, "indicator.html", context, status=status)


def dataset_services(request, group, name):
    try:
        result = container().evaluate_service_slos(f"{group}/{name}")
    except UnknownDataset:
        return JsonResponse({"error": "unknown_dataset", "message": f"no dataset {group}/{name}"}, status=404)
    except PolicyError as exc:
        return JsonResponse({"error": "bad_policy", "message": str(exc)}, status=500)
    except DecisionRefused as exc:
        return JsonResponse(_refusal(exc), status=409)
    return JsonResponse({"dataset_id": f"{group}/{name}", "services": [presenters.service_slo(i) for i in result]})
