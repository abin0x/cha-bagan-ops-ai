"""The incident's autonomy level and the guarded route action, over JSON and the operator pages.

The level is a named control like the takeover: only a named SRE sets it, from the
displayed version. The route action is a command of the IncidentCommand port.
"""
from django.http import JsonResponse
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from adapters.persistence import guarded
from adapters.persistence.handoff import HandoffError
from entrypoints.api import handoff as views

BOOLEAN_FIELDS = {"true": True, "false": False}


@never_cache
@require_http_methods(["GET", "POST"])
def autonomy(request, incident_id, html=False):
    roles, services, denied = views._identify(request, html)
    if denied is not None:
        return denied
    if request.method == "GET":
        if html:
            return redirect("operator-incident", incident_id=incident_id)
        try:
            return JsonResponse(guarded.autonomy(incident_id, services=views._read_scope(roles, services)))
        except HandoffError as exc:
            return views._error(request, html, exc.code, exc.message, exc.status)
    if "sre" not in roles:
        return views._error(request, html, "forbidden", "The autonomy level of an incident is set by a named SRE.", 403)
    try:
        body = views._payload(request, html)
        version = body.get("version")
        if html:
            version = int(version) if isinstance(version, str) and version.isdecimal() else -1
        data = guarded.change_autonomy(incident_id, level=body.get("level"), version=version,
                                       actor=request.user.get_username(), role="sre", rationale=body.get("rationale"))
    except HandoffError as exc:
        return views._error(request, html, exc.code, exc.message, exc.status)
    except ValueError as exc:
        return views._error(request, html, "invalid-field", str(exc), 422)
    if html:
        return redirect("operator-incident", incident_id=incident_id)
    return JsonResponse(data)


def _flag(data, field, html, *, default=None):
    value = data.get(field, default)
    if html and isinstance(value, str):
        value = BOOLEAN_FIELDS.get(value, value)
    if type(value) is not bool:
        raise ValueError(f"{field} must be true or false.")
    return value


def _route_arguments(data, html):
    arguments = {
        "route": data.get("route"),
        "dry_run": _flag(data, "dry_run", html),
        "approve": _flag(data, "approve", html, default=False),
    }
    # Optional and additive: passed on only when the request carries them.
    acknowledged = data.getlist("acknowledged_holds") if html else data.get("acknowledged_holds")
    if acknowledged not in (None, "", []):
        arguments["acknowledged_holds"] = acknowledged
    plan_key = data.get("plan_key")
    if plan_key not in (None, ""):
        arguments["plan_key"] = plan_key
    return arguments


@never_cache
@require_POST
def route_actions(request, incident_id, html=False):
    roles, _, denied = views._identify(request, html)
    if denied is not None:
        return denied
    role = next((name for name in ("platform", "sre") if name in roles), None)
    if role is None:
        return views._error(request, html, "forbidden",
                            "A route action is requested by a named SRE or platform engineer.", 403)
    try:
        data = views._payload(request, html)
        result = views.commands.request_route_action(incident_id, request.user.get_username(), {
            "role": role, "idempotency_key": views._key(request, data), **_route_arguments(data, html),
        })
    except HandoffError as exc:
        return views._handoff_error(request, html, exc)
    except ValueError as exc:
        return views._error(request, html, "invalid-field", str(exc), 422)
    return views._result(request, html, result)
