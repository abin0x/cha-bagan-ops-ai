"""Read-only console pages: the audit trail, the overview and platform health.

Each needs a named operator, like the incident list, and reads with the same service
scope. Nothing here changes state.
"""
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from time import monotonic

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from adapters.config.store import ConfigUnavailable
from adapters.fixtures.part1 import UnknownDataset
from adapters.live_telemetry import TelemetryUnavailable
from adapters.persistence import console_reads
from config.container import container
from core.decision.time_base import DecisionRefused, TimeBasesDiffer
from core.usecases import overview as series
from entrypoints.api import health, monitoring
from entrypoints.api.handoff import _error, _identify, _read_scope

ACTOR_KINDS = ("human", "agent", "system")
MAX_LIMIT = 500
QUEUE_ALERT_SECONDS = 30            # deploy/telemetry/platform-alerts.yaml, ChaBaganWorkerBacklog
# The platform's own objective: reasoning jobs that end without failing.
PLATFORM_JOB_OBJECTIVE = 0.99
DIAGNOSIS_SECONDS = 300           # how long a diagnosis read for the overview is reused
_diagnoses = {}
PROFILES = {"original": "legacy", "corrected": "official-corrected", "advanced": "official-corrected",
            "agentic": "official-corrected", "variants": "team-generated", "live": "live"}


def _now():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.isoformat() if value else None


def _float(value, digits=6):
    return None if value is None else round(float(value), digits)


def _signed_in(request):
    roles, groups, denied = _identify(request, False)
    if denied is not None:
        return None, denied
    if not roles.intersection({"owner", "sre", "platform"}):
        return None, _error(request, False, "forbidden", "These operational reads require a service role.", 403)
    return _read_scope(roles, groups)["services"], None


def _invalid(request, message):
    return _error(request, False, "invalid-field", message, 422)


@never_cache
@require_GET
def history(request):
    scope, denied = _signed_in(request)
    if denied is not None:
        return denied
    kind = request.GET.get("type") or None
    actor = request.GET.get("actor") or None
    if kind is not None and len(kind) > 100:
        return _invalid(request, "type is at most 100 characters.")
    if actor is not None and actor not in ACTOR_KINDS:
        return _invalid(request, "actor must be human, agent or system.")
    try:
        limit = int(request.GET.get("limit", "300"))
    except ValueError:
        return _invalid(request, "limit must be a whole number.")
    if not 1 <= limit <= MAX_LIMIT:
        return _invalid(request, f"limit must be between 1 and {MAX_LIMIT}.")
    return JsonResponse(console_reads.history(services=scope, kind=kind, actor=actor, limit=limit))


@never_cache
@require_GET
def entity_history(request, entity):
    scope, denied = _signed_in(request)
    if denied is not None:
        return denied
    if not entity.strip() or len(entity) > 200:
        return _invalid(request, "Supply an incident, effect or control id of up to 200 characters.")
    try:
        return JsonResponse(console_reads.entity_history(entity, services=scope))
    except console_reads.NotFound:
        return _error(request, False, "not-found", "Nothing is recorded under this id.", 404)


def _diagnose(box):
    """(severity, cause kind) of a dataset at a cutoff, read once per few minutes, or None."""
    def facts(dataset_id, cutoff):
        key = (dataset_id, cutoff)
        hit = _diagnoses.get(key)
        if hit and hit[0] > monotonic():
            return hit[1]
        try:
            as_of = datetime.fromisoformat(cutoff) if isinstance(cutoff, str) else None
            try:
                found = box.diagnose(dataset_id, as_of=as_of)
            except ValueError:
                found = box.diagnose(dataset_id)
            cause = found.attribution.cause
            value = (found.severity.level, cause.kind if cause else None)
        except (KeyError, ValueError, TelemetryUnavailable, TimeBasesDiffer, DecisionRefused):
            value = None
        _diagnoses[key] = (monotonic() + DIAGNOSIS_SECONDS, value)
        return value
    return facts


def _slo_row(dataset_id, report, end):
    budget = report.error_budget
    remaining = budget.remaining if budget else None
    if remaining is None:
        return None
    fastest = min(report.tiers, key=lambda tier: tier.tier, default=None)
    current = fastest.long.decisive.value if fastest else report.burn.value
    return {
        "service": report.service,
        "journey": dataset_id,
        "objective": _float(report.objective),
        "budget_remaining": _float(min(max(remaining, Fraction(0)), Fraction(1))),
        "budget_window": f"{budget.window.days}d",
        # The current burn: the fastest tier's long window (the whole indicator window is in `burn_whole`).
        "burn_rate": _float(current, 4) or 0.0,
        "burn_tier": fastest.tier if fastest else None,
        "burn_whole": _float(report.burn.value, 4),
        "status": series.slo_status(remaining, report.alert.route, current),
        "alert": report.alert.route,
        "sparkline": [_float(rate) for rate in series.sparkline(report.timeline, end)],
    }


@never_cache
@require_GET
def overview(request):
    scope, denied = _signed_in(request)
    if denied is not None:
        return denied
    chosen = request.GET.get("range") or "24h"
    if chosen not in series.RANGES:
        return _invalid(request, f"range must be one of {', '.join(series.RANGES)}.")
    service = request.GET.get("service") or None
    if service is not None and len(service) > 200:
        return _invalid(request, "service is at most 200 characters.")
    box = container()
    load = console_reads.incident_load(services=scope, service=service, diagnose=_diagnose(box))
    span, step = series.RANGES[chosen]
    dataset_id = request.GET.get("dataset") or load.pop("focus_dataset")
    load.pop("focus_dataset", None)
    notes, slos, report = [], [], None
    if dataset_id:
        try:
            report = box.evaluate_slo(dataset_id).report
            if scope is not None and report.service not in scope:
                return _error(request, False, "unknown-dataset", "Unknown dataset.", 404)
        except UnknownDataset:
            return _error(request, False, "unknown-dataset", "Unknown dataset.", 404)
        except (TelemetryUnavailable, TimeBasesDiffer) as exc:
            notes.append(f"{dataset_id}: {exc}")
    else:
        notes.append("No incident has been opened yet, so no dataset is in focus.")
    end = report.decision_time if report else box.clock.now()
    points = series.regroup(report.timeline if report else (), end, span, step)
    requests, failures = series.totals(points)
    if report:
        row = _slo_row(dataset_id, report, end)
        if row:
            slos.append(row)
        notes.extend(report.notes)
    return JsonResponse({
        "range": chosen,
        "service": service,
        "observed_at": box.clock.now().isoformat(),
        "dataset_id": dataset_id,
        "decision_time": _iso(report.decision_time) if report else None,
        "window": {"start": (end - span).isoformat(), "end": end.isoformat()},
        "bucket_minutes": int(step / timedelta(minutes=1)),
        "source_profile": PROFILES.get((dataset_id or "").split("/")[0], "team-generated"),
        "simulated_series": False,
        "kpis": {
            "success_rate": _float(1 - Fraction(failures, requests)) if requests else None,
            "requests": requests,
            "failures": failures,
            **{key: load.pop(key) for key in (
                "open_incidents", "by_severity", "needs_human", "escalated", "resolved", "mtta_min", "mttr_min",
                "mtta_n", "mttr_n", "agent_steps", "agent_rejected", "agent_tokens", "kill_switch")},
        },
        "series": [
            {"t": p.start.isoformat(), "requests": p.requests, "failures": p.failures,
             "error_rate": _float(p.error_rate), "covered": p.covered}
            for p in points
        ],
        "lifecycle": load["lifecycle"],
        "causes": load["causes"],
        "guards": load["guards"],
        "slos": slos,
        "queue": load["queue"],
        "services": sorted(set(console_reads.scopes(scope)) | ({report.service} if report else set())),
        "notes": list(notes),
    })


def _component(key, name, kind, status, detail, evidence, now, last_ok=None):
    return {"key": key, "name": name, "kind": kind, "status": status, "detail": detail,
            "last_ok_at": _iso(last_ok if last_ok is not None else (now if status == "ready" else None)),
            "checked_at": now.isoformat(), "evidence": evidence}


def _alert(name, firing, condition, clear_condition, value, evidence, since=None, history=()):
    transitions = list(history)
    if firing and since is not None and not transitions:
        transitions.append({"at": _iso(since), "state": "firing", "value": value})
    return {"name": name, "state": "firing" if firing else "clear", "condition": condition,
            "clear_condition": clear_condition, "transitions": transitions, "value": value, "evidence": evidence}


def _page_alert(now, services):
    paged = console_reads.paged_incidents(services=services)
    transitions = []
    for item in reversed(paged):
        value = f"{item['dataset_id']}: {item['text'] or 'page tier firing'}"
        if item["opened_at"]:
            transitions.append({"at": _iso(item["opened_at"]), "state": "firing", "value": value})
        if item["closed_at"]:
            transitions.append({"at": _iso(item["closed_at"]), "state": "clear", "value": f"{item['dataset_id']}: closed"})
    still = [item for item in paged if item["open"]]
    return _alert(
        "Indicator crosses the page burn threshold", bool(still),
        "a tier whose action is page fires: long and short window both above the tier factor",
        "the incident it opened is closed after a verified recovery",
        f"{len(still)} open paged incident(s)" if still else "no open paged incident",
        "Read from the evidence packets of the incidents (newest ten); with fixture telemetry there "
        "is no live indicator to watch. Prometheus evaluates ChaBaganPairedSloBurn on a live source.",
        history=transitions,
    )


@never_cache
@require_GET
def platform_health(request):
    scope, denied = _signed_in(request)
    if denied is not None:
        return denied
    now = _now()
    stale_after = settings.WORKER_STALE_AFTER_SECONDS
    database = health._database_check()
    configuration = health._configuration_check()
    worker = console_reads.worker_state(stale_after, now)
    events = console_reads.event_count()
    try:
        box = container()
        ports = box.ports
    except ConfigUnavailable:
        box = ports = None

    components = [
        _component(f"api:{settings.INSTANCE_ID}", f"API instance {settings.INSTANCE_ID}", "api", "ready",
                   "Answered this request. The balancer probe above shows every instance.", "this response", now),
        _component("database", "Shared PostgreSQL", "database", "ready" if database["status"] == "ok" else "down",
                   "Answers SELECT 1." if database["status"] == "ok" else f"Failed: {database.get('error')}",
                   "SELECT 1 from this instance", now),
    ]
    beat = worker["last_seen"]
    age = round((now - beat).total_seconds(), 1) if beat else None
    components.append(_component(
        "worker", f"Worker {worker['worker_id'] or ''}".strip(), "worker",
        {"running": "ready", "stale": "degraded", "absent": "down"}[worker["state"]],
        f"Heartbeat {age} s ago (stale after {stale_after} s); {worker['backlog']} job(s) queued."
        if beat else "No worker has reported in.",
        "worker heartbeat row in the shared database", now, last_ok=beat,
    ))
    configured = worker["openai_configured"]
    components.append(_component(
        "reasoning", "Reasoning adapters", "model",
        "ready" if configured else "degraded" if configured is False else "unknown",
        f"Rules adapter: {getattr(ports, 'reasoning', 'unknown')}. Hosted model key on the worker: "
        + ("configured." if configured else "missing; hosted runs fall back to manual review." if configured is False
           else "not reported."),
        "worker heartbeat (whether the key is set, never the key)", now,
        last_ok=beat if configured else None,
    ))
    rejected = configuration["rejected"]
    components.append(_component(
        "configuration", "Configuration files", "backend", "ready" if not rejected else "degraded",
        "Every file passed validation." if not rejected else "; ".join(
            f"{item['file']}: {item['reason']} (serving {item['serving']})" for item in rejected),
        "GET /status configuration states", now,
    ))
    try:
        datasets = len(box.metrics.datasets()) if box else 0
        components.append(_component(
            "telemetry", "Telemetry source", "collector", "ready" if datasets else "degraded",
            f"{getattr(ports, 'metrics_query', 'unknown')} adapter: {datasets} dataset(s) readable.",
            "dataset listing through the metrics port", now,
        ))
    except (TelemetryUnavailable, OSError) as exc:
        components.append(_component("telemetry", "Telemetry source", "collector", "down", str(exc),
                                     "dataset listing through the metrics port", now))
    components.append(_component(
        "audit", "Audit store (event log)", "database", "ready" if database["status"] == "ok" else "down",
        f"{events['n']} event(s) recorded; newest #{events['last'] or 0}.",
        f"{getattr(ports, 'audit_store', 'unknown')} audit store", now,
    ))
    target = monitoring.recovery_target()
    revisions = monitoring.controller_revisions(target)
    if revisions is not None:
        components.append(_component(
            "controller", "Recovery controller target", "backend", "ready" if not revisions["mismatched"] else "degraded",
            f"{revisions['matching']} applied as approved, {revisions['mismatched']} differ, "
            f"{revisions['unobserved']} not observed yet.",
            "controller revisions read from the controlled Git target", now,
        ))

    oldest = worker["oldest_queued_at"]
    queue_age = (now - oldest).total_seconds() if oldest else 0
    jobs = worker["jobs"]
    ended = jobs["finished"] + jobs["failed"]
    alerts = [
        _page_alert(now, scope),
        _alert("Worker stalled", worker["state"] != "running" and database["status"] == "ok",
               f"no worker heartbeat for more than {stale_after} s while the database answers",
               "a fresh heartbeat arrives", f"last heartbeat {age} s ago" if beat else "no heartbeat",
               "Evaluated by this API from the heartbeat table; Prometheus evaluates ChaBaganWorkerStalled "
               "on the same values from GET /metrics.",
               since=beat + timedelta(seconds=stale_after) if beat else None),
        _alert("Action queue too old", worker["backlog"] > 0 and queue_age > QUEUE_ALERT_SECONDS,
               f"a job is queued and the oldest has waited more than {QUEUE_ALERT_SECONDS} s",
               "the queue drains or the oldest job is younger than the threshold",
               f"{worker['backlog']} queued, oldest {round(queue_age)} s" if oldest else "queue empty",
               "Evaluated by this API from the job table; Prometheus evaluates ChaBaganWorkerBacklog.",
               since=oldest + timedelta(seconds=QUEUE_ALERT_SECONDS) if oldest else None),
        _alert("Controller reverted an approved action", bool(revisions and revisions["mismatched"]),
               "the revision the controller applied differs from the approved merge",
               "the applied revision matches the approved merge again",
               f"{revisions['mismatched']} mismatched" if revisions else "no controlled target configured",
               "Read from the controlled Git target; Prometheus evaluates ChaBaganControllerDrift."),
    ]
    return JsonResponse({
        "observed_at": now.isoformat(),
        "instance": settings.INSTANCE_ID,
        "adapter_mode": " · ".join(f"{name} {getattr(ports, name, 'unknown')}" for name in (
            "clock", "metrics_query", "reasoning", "audit_store")) if ports else "configuration unavailable",
        "platform_time": box.clock.now().isoformat() if box else None,
        "last_sync_at": None,
        "last_event_seq": events["last"] or 0,
        "components": components,
        "worker": {key: worker[key] for key in ("state", "queue_age_s", "backlog", "last_heartbeat_at")},
        "jobs": jobs,
        "alerts": alerts,
        "platform_slo": {"objective": PLATFORM_JOB_OBJECTIVE, "good": jobs["finished"], "total": ended,
                         "window": "every reasoning job recorded", "measures": "reasoning jobs that end without failing"},
        "source_profile": "live",
    })
