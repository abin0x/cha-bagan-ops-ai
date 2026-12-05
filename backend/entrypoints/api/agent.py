"""GET /agent: what the agent may do, how much it has used, and the changes people made.

Read like /history: a named operator; a service owner sees only incidents of their
own services.
"""
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from adapters.config.store import ConfigUnavailable
from adapters.persistence.agent_reads import agent_view
from entrypoints.api.handoff import _error, _identify, _read_scope


@never_cache
@require_GET
def agent(request):
    roles, services, denied = _identify(request, False)
    if denied is not None:
        return denied
    try:
        return JsonResponse(agent_view(services=_read_scope(roles, services)))
    except ConfigUnavailable as exc:
        return _error(request, False, "configuration-unavailable", str(exc), 503)
