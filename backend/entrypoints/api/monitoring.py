"""Expose bounded platform and live SLO measurements for an independent scraper."""
import json

from django.conf import settings
from django.db.models import BigIntegerField, Count, Min, Q, Sum
from django.db.models.fields.json import KT
from django.db.models.functions import Cast

from adapters.config.slo_file import load_policy
from adapters.persistence.models import ControlledRecovery, EventRecord, ReasoningJob, WorkerHeartbeat
from adapters.remediation.local_git import LocalGitRecovery
from core.ports.remediation import RecoveryTargetError


CONTROLLER_STATES = ("AWAITING_APPLY", "VERIFYING", "AWAITING_H3", "RECOVERY_HELD")


def metric(name, value, **labels):
    dimensions = ",".join(f"{key}={json.dumps(text)}" for key, text in labels.items())
    selector = f"{{{dimensions}}}" if dimensions else ""
    return f"cha_bagan_{name}{selector} {value}"


def controller_revisions(target):
    """How many approved merges the controller shows as applied, applied otherwise, or not yet."""
    if target is None:
        return None
    expected = ControlledRecovery.objects.filter(incident__state__in=CONTROLLER_STATES).values_list(
        "incident_id", "details__merge__revision",
    )
    matching = mismatched = unobserved = 0
    for incident, revision in expected:
        if not revision:
            continue
        try:
            applied = target.observe_applied(str(incident))
        except RecoveryTargetError:
            applied = None
        if not applied:
            unobserved += 1
        elif applied["revision"] == revision:
            matching += 1
        else:
            mismatched += 1
    return {"matching": matching, "mismatched": mismatched, "unobserved": unobserved}


def _controller_metrics(target):
    counts = controller_revisions(target)
    if counts is None:
        return []
    return [metric("controller_revisions", value, state=state) for state, value in counts.items()]


def recovery_target():
    return LocalGitRecovery(settings.CONTROLLED_RECOVERY_ROOT) if settings.CONTROLLED_RECOVERY_ROOT else None


def platform_metrics():
    heartbeat = WorkerHeartbeat.objects.order_by("-last_seen").values_list("last_seen", flat=True).first()
    queued = ReasoningJob.objects.filter(status="queued").aggregate(count=Count("pk"), oldest=Min("queued_at"))
    attempts = EventRecord.objects.filter(type__in=("reasoning_started", "reasoning_queued", "reasoning_failed"))
    counts = dict(attempts.values("type").annotate(count=Count("pk")).order_by().values_list("type", "count"))
    budget_stops = attempts.filter(type="reasoning_failed", payload__error_code="incident-budget-exhausted").count()
    hosted = EventRecord.objects.filter(type="model_attempt_receipt", payload__provider__adapter="openai")
    known = Q(payload__provider__usage_status__in=["measured", "partial"])
    usage = hosted.aggregate(
        receipts=Count("pk"), measured=Count("pk", filter=Q(payload__provider__usage_status="measured")),
        inputs=Sum(Cast(KT("payload__provider__input_tokens"), BigIntegerField()), filter=known),
        outputs=Sum(Cast(KT("payload__provider__output_tokens"), BigIntegerField()), filter=known),
    )
    # A lifetime counter of distinct incidents ever independently verified.
    verified = (EventRecord.objects.filter(type="controlled_recovery_measured",
                                           payload__verification__status="verified",
                                           payload__verification__digest__gt="")
                .values("stream_id").order_by().distinct().count())
    target = recovery_target()
    return [
        metric("database_ready", 1),
        metric("worker_heartbeat_timestamp_seconds", heartbeat.timestamp() if heartbeat else 0),
        metric("worker_stale_after_seconds", settings.WORKER_STALE_AFTER_SECONDS),
        metric("worker_queued_jobs", queued["count"]),
        metric("worker_oldest_queued_timestamp_seconds", queued["oldest"].timestamp() if queued["oldest"] else 0),
        metric("reasoning_attempts_total", counts.get("reasoning_started", 0)),
        metric("reasoning_retries_total", counts.get("reasoning_queued", 0)),
        metric("reasoning_failures_total", counts.get("reasoning_failed", 0)),
        metric("reasoning_budget_stops_total", budget_stops),
        metric("hosted_attempt_receipts_total", usage["receipts"]),
        metric("hosted_fully_metered_attempts_total", usage["measured"]),
        metric("hosted_reported_tokens_total", usage["inputs"] or 0, direction="input"),
        metric("hosted_reported_tokens_total", usage["outputs"] or 0, direction="output"),
        metric("independently_verified_incidents_total", verified),
        *_controller_metrics(target),
    ]


def live_slo_metrics(box):
    if not box.ports.live:
        return []
    service = box.ports.live.service
    policy = load_policy(settings.SLO_CONFIG, service)
    report = box.evaluate_slo(f"live/{service}", policy=policy).report
    lines = [metric("slo_source_available", 1, service=service)]
    for tier in report.tiers:
        for window, burn in (("long", tier.long), ("short", tier.short)):
            labels = {"service": service, "tier": str(tier.tier), "action": tier.action, "window": window}
            lines.append(metric("slo_window_coverage", float(burn.coverage), **labels))
            value = burn.decisive.value
            if value is None:
                continue
            breached = value > tier.factor if tier.comparison == ">" else value >= tier.factor
            lines.extend((metric("slo_window_burn", float(value), **labels),
                          metric("slo_window_breaching", int(breached), **labels)))
    return lines
