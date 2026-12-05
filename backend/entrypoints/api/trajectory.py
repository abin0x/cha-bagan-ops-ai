"""GET /incidents/<id>/trajectory: the agent's recorded steps for one incident, in order.

The same operators who may read the incident may read its trajectory: a signed-in SRE or
platform engineer, or the owner of the incident's service. Anyone else gets the same 404
as for the incident itself.
"""
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from adapters.persistence.handoff import HandoffError, _incident
from adapters.reasoning.agent_trajectory import load_trajectory
from config.container import container
from entrypoints.api.handoff import _error, _identify, _read_scope


@never_cache
@require_GET
def trajectory(request, incident_id):
    roles, services, denied = _identify(request, False)
    if denied is not None:
        return denied
    try:
        incident = _incident(incident_id, _read_scope(roles, services))
    except HandoffError as exc:
        return _error(request, False, exc.code, exc.message, exc.status)
    return JsonResponse(load_trajectory(container().audit_store, str(incident.pk)))
