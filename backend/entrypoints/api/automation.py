"""Named session controls for global stop and incident takeover."""

from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from adapters.persistence import automation
from adapters.persistence.handoff import HandoffError, _incident
from entrypoints.api.handoff import _error, _identify, _payload


@never_cache
@require_http_methods(["GET", "POST"])
def control(request, incident_id=None, html=False):
    roles, _, denied = _identify(request, html)
    if denied is not None:
        return denied
    if "sre" not in roles:
        return _error(request, html, "forbidden", "Automation controls require a named SRE.", 403)
    try:
        if incident_id is not None:
            _incident(incident_id)
        if request.method == "GET":
            data = automation.snapshot(incident_id)
        else:
            body = _payload(request, html)
            active, version = body.get("active"), body.get("version")
            if html:
                active = {"true": True, "false": False}.get(active)
                version = int(version or "-1")
            data = automation.change(active=active, version=version, actor=request.user.get_username(), role="sre",
                                     rationale=body.get("rationale"), incident_id=incident_id)
            if html:
                return redirect(request.path)
    except (automation.ControlError, HandoffError) as exc:
        return _error(request, html, exc.code, str(exc), exc.status)
    except ValueError as exc:
        return _error(request, html, "invalid-field", str(exc), 422)
    return render(request, "operator_automation.html", {"control": data, "incident_id": incident_id}) if html else JsonResponse(data)
