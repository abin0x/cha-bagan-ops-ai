"""SLO endpoints and the plain indicator page.

GET /api/datasets                       datasets the metrics source can answer for
GET /api/datasets/<set>/<name>/slo      indicator, exclusions and ladder for one dataset
        ?objective=0.99                 evaluate the stored telemetry under another objective
        ?as_of=<ISO time>               what was known at an earlier moment in the window
GET /api/datasets/<set>/<name>/services one entry per service in the directory: its SLO, or its internal metrics
GET /api/datasets/<set>/<name>/diagnosis severity, attribution with evidence and gaps, amplification, proposal,
                                        and the safety chain's answer for the action the diagnosis leads to
GET /                                   the same report as a page
"""
from datetime import datetime

from django.http import JsonResponse
from django.shortcuts import render

from adapters import presenters
from adapters.fixtures.part1 import UnknownDataset
from adapters.live_telemetry import TelemetryUnavailable
from config.container import container
from core.decision.time_base import DecisionRefused
from core.reasoning.contract import build_request, check_output
from core.safety.facts import Runtime
from core.slo.policy import PolicyError


class BadRequest(ValueError):
    pass


def _kill_switch():
    """The kill switch as it stands now, or None when its state cannot be read: the
    autonomy guard then holds rather than assume it is off."""
    try:
        from adapters.persistence import automation

        return bool(automation.paused())
    except Exception:
        return None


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


def _unavailable(exc):
    return JsonResponse({"error": "telemetry-unavailable", "message": str(exc), "source": exc.source}, status=503)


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
    except TelemetryUnavailable as exc:
        return _unavailable(exc)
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
        except TelemetryUnavailable as exc:
            context["problem"], status = str(exc), 503
    return render(request, "indicator.html", context, status=status)


def dataset_services(request, group, name):
    try:
        result = container().evaluate_service_slos(f"{group}/{name}")
    except UnknownDataset:
        return JsonResponse({"error": "unknown_dataset", "message": f"no dataset {group}/{name}"}, status=404)
    except DecisionRefused as exc:
        return JsonResponse(_refusal(exc), status=409)
    except TelemetryUnavailable as exc:
        return _unavailable(exc)
    return JsonResponse({"dataset_id": f"{group}/{name}", "services": [presenters.service_slo(i) for i in result]})


def dataset_diagnosis(request, group, name):
    dataset_id = f"{group}/{name}"
    box = container()
    try:
        bundle, result = box.diagnosis_snapshot(dataset_id)
    except UnknownDataset:
        return JsonResponse({"error": "unknown_dataset", "message": f"no dataset {dataset_id}"}, status=404)
    except DecisionRefused as exc:
        return JsonResponse(_refusal(exc), status=409)
    except TelemetryUnavailable as exc:
        return _unavailable(exc)
    proposal = None
    if result.attribution.status != "NO_FAILURE" and result.attribution.evidence:
        untrusted = tuple(line.message for line in bundle.logs)
        ask = build_request(f"DIAG:{dataset_id}", result.attribution, box.ports.allowed_actions, untrusted)
        output = box.reasoning.propose(ask)
        check = check_output(output.raw, ask) if output.available else None
        proposal = {
            "adapter": output.adapter,
            "available": output.available,
            "failure": output.failure,
            "accepted": bool(check and check.accepted),
            "violations": [{"layer": v.layer, "code": v.code, "detail": v.detail} for v in (check.violations if check else ())],
            "plan": None if not (check and check.accepted) else {
                "ladder_level": check.proposal.ladder_level, "action": check.proposal.action,
                "target": check.proposal.target, "field": check.proposal.field, "to_value": check.proposal.to_value,
                "additional_changes": list(check.proposal.additional_changes),
                "evidence": list(check.proposal.evidence), "rationale": check.proposal.rationale,
                "idempotency_key": check.proposal.idempotency_key,
            },
            "note": "A proposal only. Nothing is executed from this endpoint.",
        }
    assessment = box.assess_safety(bundle, result, Runtime(kill_switch=_kill_switch()))
    return JsonResponse(presenters.diagnosis(result, proposal, presenters.safety(assessment, box.safety_policy())))
