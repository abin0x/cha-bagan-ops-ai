"""Liveness, readiness and platform status.

/healthz  the process is up. Checks nothing else.
/readyz   the instance can serve requests: the database answers. The load balancer
          polls this and stops routing to an instance that returns 503.
          Other dependencies are reported as "degraded" but do not fail readiness:
          the incident list and history must stay readable when they are down.
/status   what the platform knows about itself, including the state of each configuration file.

A configuration file that fails validation does not fail readiness. The instance keeps
serving with the last valid version (or, if there has never been one, answers the
requests that need it with 503 and the reason). Both instances read the same files, so
failing readiness on a bad edit would take every instance out of rotation at once and
replace a clear error message with an empty one from the load balancer.
"""
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.db import DatabaseError, connection
from django.http import HttpResponse, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from adapters.config.store import ConfigUnavailable
from adapters.live_telemetry import TelemetryUnavailable
from adapters.persistence.models import EventRecord, WorkerHeartbeat
from config.container import configuration, container
from core.decision.time_base import TimeBasesDiffer
from entrypoints.api import monitoring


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


def _configuration_check():
    files = configuration.states()
    bad = [item for item in files if item["state"] != "valid"]
    return {
        "status": "degraded" if bad else "ok",
        "rejected": [{"file": item["file"], "reason": item["reason"], "serving": item["serving"]} for item in bad],
    }


def healthz(request):
    return JsonResponse({"status": "ok", "instance": settings.INSTANCE_ID})


def readyz(request):
    database = _database_check()
    ready = database["status"] == "ok"
    checks = {"database": database, "configuration": _configuration_check()}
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


def _metrics_response(lines):
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; version=0.0.4; charset=utf-8")


@never_cache
@require_GET
def metrics(request):
    if _database_check()["status"] == "ok":
        try:
            return _metrics_response(monitoring.platform_metrics())
        except DatabaseError:
            connection.close()
    return _metrics_response([monitoring.metric("database_ready", 0)])


@never_cache
@require_GET
def slo_metrics(request):
    box = container()
    try:
        return _metrics_response(monitoring.live_slo_metrics(box))
    except (TelemetryUnavailable, TimeBasesDiffer):
        return _metrics_response([monitoring.metric("slo_source_available", 0, service=box.ports.live.service)])


def status(request):
    files = configuration.states()
    try:
        box = container()
        ports = {
            "clock": box.ports.clock,
            "metrics_query": box.ports.metrics_query,
            "reasoning": box.ports.reasoning,
            "reasoning_loop": box.ports.reasoning_loop,
            "audit_store": box.ports.audit_store,
        }
        platform_time = box.clock.now().isoformat()
    except ConfigUnavailable:
        ports, platform_time = None, None
    return JsonResponse(
        {
            "instance": settings.INSTANCE_ID,
            "ports": ports,
            "platform_time": platform_time,
            "configuration": {
                "state": "ok" if all(item["state"] == "valid" for item in files) else "degraded",
                "files": files,
            },
            "events_stored": EventRecord.objects.count(),
            "worker": _worker_check(),
        }
    )
