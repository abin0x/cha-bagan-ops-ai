"""Liveness, readiness and platform status.

/healthz  the process is up. Checks nothing else.
/readyz   the instance can serve requests: the database answers. The load balancer
          polls this and stops routing to an instance that returns 503.
          Other dependencies are reported as "degraded" but do not fail readiness:
          the incident list and history must stay readable when they are down.
/status   what the platform knows about itself.
"""
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.db import connection
from django.http import JsonResponse

from adapters.persistence.models import EventRecord, WorkerHeartbeat
from config.container import container


def _database_check():
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return {"status": "ok"}
    except Exception as exc:  # any failure to reach the store means not ready
        connection.close()
        return {"status": "down", "error": type(exc).__name__}


def _worker_check():
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.WORKER_STALE_AFTER_SECONDS)
    newest = WorkerHeartbeat.objects.order_by("-last_seen").first()
    if newest is None:
        return {"status": "degraded", "detail": "no worker has reported in", "openai_configuration": "unknown"}
    age = (datetime.now(timezone.utc) - newest.last_seen).total_seconds()
    configuration = "unknown"
    if newest.last_seen >= cutoff and newest.openai_configured is not None:
        configuration = "configured" if newest.openai_configured else "missing"
    return {
        "status": "ok" if newest.last_seen >= cutoff else "degraded",
        "worker_id": newest.worker_id,
        "last_seen_seconds_ago": round(age, 1),
        "openai_configuration": configuration,
    }


def healthz(request):
    return JsonResponse({"status": "ok", "instance": settings.INSTANCE_ID})


def readyz(request):
    database = _database_check()
    ready = database["status"] == "ok"
    checks = {"database": database}
    if ready:
        checks["worker"] = _worker_check()
    degraded = [name for name, check in checks.items() if check["status"] == "degraded"]
    body = {
        "status": "ready" if ready else "not_ready",
        "instance": settings.INSTANCE_ID,
        "degraded": degraded,
        "checks": checks,
    }
    return JsonResponse(body, status=200 if ready else 503)


def status(request):
    box = container()
    return JsonResponse(
        {
            "instance": settings.INSTANCE_ID,
            "ports": {
                "clock": box.ports.clock,
                "metrics_query": box.ports.metrics_query,
                "reasoning": box.ports.reasoning,
                "audit_store": box.ports.audit_store,
            },
            "platform_time": box.clock.now().isoformat(),
            "events_stored": EventRecord.objects.count(),
            "worker": _worker_check(),
        }
    )
