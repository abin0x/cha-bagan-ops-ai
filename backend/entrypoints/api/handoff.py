"""HTTP and HTML entry points to the same persisted operator commands."""
import json
import uuid

from django.contrib.auth.views import redirect_to_login
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from adapters.fixtures.part1 import UnknownDataset
from adapters.persistence import handoff
from core.decision.time_base import TimeBasesDiffer


def _access(request):
    groups = set(request.user.groups.values_list("name", flat=True))
    if "sre" in groups:
        return "sre", None
    services = sorted(g.removeprefix("owner:") for g in groups if g.startswith("owner:") and g != "owner:")
    return ("owner", services) if services else (None, [])


def _error(request, html, code, message, status):
    data = {"error": code, "message": message}
    if html:
        return render(request, "operator_error.html", data, status=status)
    return JsonResponse(data, status=status)


def _identify(request, html):
    if not request.user.is_authenticated:
        response = redirect_to_login(request.get_full_path()) if html else _error(
            request, False, "authentication-required", "Sign in as a named operator.", 401)
        return None, [], response
    role, services = _access(request)
    if role is None:
        return None, [], _error(request, html, "forbidden", "The session has no incident review scope.", 403)
    return role, services, None


def _payload(request, html):
    if html:
        return request.POST
    if request.content_type != "application/json":
        raise ValueError("Expected an application/json request.")
    try:
        data = json.loads(request.body)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid JSON.") from exc
    if not isinstance(data, dict):
        raise ValueError("A command must be a JSON object.")
    return data


def _key(request, data):
    header = request.headers.get("Idempotency-Key")
    body = data.get("idempotency_key")
    if header and body is not None and header != body:
        raise ValueError("Header and body idempotency keys differ.")
    key = header or body
    if not isinstance(key, str) or not key.strip() or len(key) > 128:
        raise ValueError("Supply an idempotency key of up to 128 characters.")
    return key


def _result(request, html, data):
    if html:
        return redirect("operator-incident", incident_id=data["id"])
    return JsonResponse(data, status=200 if data["receipt"]["replayed"] else 202)


@never_cache
@require_http_methods(["GET", "POST"])
def incidents(request, html=False):
    role, services, denied = _identify(request, html)
    if denied is not None:
        return denied
    if request.method == "GET":
        items = handoff.list_incidents(services=services)
        if html:
            return render(request, "operator_index.html", {"items": items, "role": role, "key": uuid.uuid4()})
        return JsonResponse({"items": items, "total": len(items)})
    if role != "sre":
        return _error(request, html, "forbidden", "Only an on-call SRE can start an investigation.", 403)
    try:
        data = _payload(request, html)
        dataset = data.get("dataset_id")
        if not isinstance(dataset, str) or not dataset or len(dataset) > 200:
            raise ValueError("A valid dataset_id is required.")
        cutoff = data.get("as_of")
        if html and cutoff == "":
            cutoff = None
        if cutoff is not None and not isinstance(cutoff, str):
            raise ValueError("as_of must be an ISO timestamp with a timezone.")
        result = handoff.start(dataset, as_of=cutoff, actor=request.user.get_username(),
                               idempotency_key=_key(request, data))
    except UnknownDataset:
        return _error(request, html, "unknown-dataset", "Unknown compact dataset.", 404)
    except TimeBasesDiffer as exc:
        return _error(request, html, exc.code, str(exc), 409)
    except handoff.HandoffError as exc:
        return _error(request, html, exc.code, exc.message, exc.status)
    except ValueError as exc:
        return _error(request, html, "invalid-field", str(exc), 422)
    return _result(request, html, result)


@never_cache
@require_GET
def incident(request, incident_id, html=False):
    _, services, denied = _identify(request, html)
    if denied is not None:
        return denied
    try:
        data = handoff.detail(incident_id, services=services)
    except handoff.HandoffError as exc:
        return _error(request, html, exc.code, exc.message, exc.status)
    if html:
        finding = {k: v for k, v in (data.get("finding") or {}).items() if k != "provider"}
        return render(request, "operator_incident.html", {
            "incident": data, "key": uuid.uuid4(), "finding_json": json.dumps(finding, indent=2),
            "pending": data["state"] in {"INVESTIGATING", "PLANNING"},
        })
    return JsonResponse(data)


@never_cache
@require_POST
def attribution(request, incident_id, html=False):
    role, services, denied = _identify(request, html)
    if denied is not None:
        return denied
    try:
        data = _payload(request, html)
        revision = data.get("finding_revision")
        if html and isinstance(revision, str) and revision.isdecimal():
            revision = int(revision)
        if type(revision) is not int or revision < 1:
            raise ValueError("A positive finding_revision is required.")
        digest = data.get("evidence_digest")
        rationale = data.get("rationale", "")
        if not isinstance(digest, str) or not digest:
            raise ValueError("The displayed evidence_digest is required.")
        if not isinstance(rationale, str) or len(rationale) > 2000:
            raise ValueError("The review rationale must be text of at most 2000 characters.")
        decision = data.get("decision")
        if decision not in ("confirm", "correct", "decline"):
            raise ValueError("Select confirm, correct or decline.")
        correction = data.get("correction") if decision == "correct" else None
        if html and isinstance(correction, str):
            correction = json.loads(correction)
        if decision == "correct" and not isinstance(correction, dict):
            raise ValueError("A correction requires a complete finding.")
        result = handoff.review(incident_id, actor=request.user.get_username(), role=role, services=services or (),
                                decision=decision, finding_revision=revision, evidence_digest=digest,
                                idempotency_key=_key(request, data), rationale=rationale, correction=correction)
    except handoff.HandoffError as exc:
        return _error(request, html, exc.code, exc.message, exc.status)
    except ValueError as exc:
        return _error(request, html, "invalid-field", str(exc), 422)
    return _result(request, html, result)
