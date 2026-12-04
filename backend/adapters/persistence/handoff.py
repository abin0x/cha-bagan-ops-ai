"""Transactional incident, review and proposal use cases for the Django worker and API."""
import hashlib
import json
import time
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from adapters.fixtures.evidence import build_packet
from adapters.persistence.event_store import PostgresAuditStore
from adapters.persistence.models import ControlledRecovery, EventRecord, HandoffIncident, HandoffReceipt, ReasoningJob
from adapters.reasoning.contracts import validate_rules_finding
from adapters.reasoning.workflow import ReasoningFailure, propose, validate_finding
from core.domain.events import NewEvent


MAX_ATTEMPTS = 3
LEASE_SECONDS = 120
STEP_LIMIT, TOKEN_LIMIT, ACTIVE_SECONDS_LIMIT = 12, 60_000, 300
# Conservatively reserve bytes as tokens plus space for role instructions, schema and output.
PROMPT_AND_OUTPUT_ALLOWANCE = 6_000
ATTEMPT_SECONDS = 30
CONTROLLED_DATASET = "corrected/scenario-A"
FINDING_STATES = {"finding": "AWAITING_REVIEW", "needs_evidence": "NEEDS_REVIEW", "no_incident": "NO_INCIDENT"}


class HandoffError(Exception):
    def __init__(self, code, status, message):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _priority(impact):
    # Demo policy operates on covered five-minute observations, independently of paging.
    if impact["coverage"] >= 1 and impact["eligible"] >= 100 and impact["failed"] * 10 >= impact["eligible"]:
        return "P1"
    return "P2"


def _record(incident, kind, actor, payload):
    stream = str(incident.pk)
    store = PostgresAuditStore()
    previous = store.stream_version(stream)
    event = NewEvent(kind, actor, timezone.now(), payload)
    return store.append(stream, previous, [event])[0].version


def _scope(services):
    queryset = HandoffIncident.objects.all()
    if services is not None:
        queryset = queryset.filter(scope__in=services)
    return queryset


def _incident(incident_id, services=None, *, lock=False):
    try:
        key = uuid.UUID(str(incident_id))
    except (ValueError, TypeError):
        raise HandoffError("not-found", 404, "Unknown incident.") from None
    queryset = _scope(services)
    if lock:
        queryset = queryset.select_for_update()
    try:
        return queryset.get(pk=key)
    except HandoffIncident.DoesNotExist:
        raise HandoffError("not-found", 404, "Unknown incident.") from None


def _summary(incident):
    return {
        "id": str(incident.pk),
        "dataset_id": incident.dataset_id,
        "scope": incident.scope,
        "cutoff": incident.packet["cutoff"],
        "impact": incident.packet["impact"],
        "investigation_mode": incident.packet.get("mode", "hosted"),
        "state": incident.state,
        "priority": incident.priority,
        "finding_revision": incident.finding_revision,
    }


def list_incidents(*, services=None):
    return [_summary(row) for row in _scope(services).order_by("-created_at")]


def detail(incident_id, *, services=None):
    # Read projection, jobs and timeline from one consistent version on both replicas.
    with transaction.atomic():
        incident = _incident(incident_id, services, lock=True)
        recovery = ControlledRecovery.objects.filter(incident=incident).first()
        return {
            **_summary(incident),
            "evidence_digest": incident.evidence_digest,
            "evidence": incident.packet["evidence"],
            "gaps": incident.packet.get("gaps", []),
            "diagnosis": incident.packet.get("diagnosis") if incident.finding else None,
            "finding": incident.finding,
            "review": incident.review,
            "proposal": incident.proposal,
            "proposal_digest": _digest(incident.proposal) if incident.proposal else None,
            "controlled_recovery_enabled": bool(settings.CONTROLLED_RECOVERY_ROOT)
            and incident.dataset_id == CONTROLLED_DATASET,
            "recovery": {
                **recovery.details, "status": incident.state, "plan_revision": recovery.plan_revision,
                "plan_digest": recovery.plan_digest, "effect_id": str(recovery.effect_id),
            } if recovery else None,
            "usage": incident.usage,
            "jobs": list(incident.jobs.order_by("id").values(
                "id", "task", "input_revision", "priority", "status", "attempts", "error_code"
            )),
            "history": list(EventRecord.objects.filter(stream_id=str(incident.pk)).values(
                "version", "type", "actor", "occurred_at", "payload"
            )),
        }


def _receipt(actor, route, key, digest):
    if not isinstance(key, str) or not key.strip() or len(key) > 200:
        raise HandoffError("invalid-field", 422, "Supply an idempotency key with at most 200 characters.")
    row, created = HandoffReceipt.objects.get_or_create(
        actor=actor, route=route, key=key, defaults={"digest": digest}
    )
    if row.digest != digest:
        raise HandoffError("idempotency-conflict", 409, "This key already identifies different arguments.")
    return row, created


def _result(receipt, created):
    result = detail(receipt.incident_id)
    result["receipt"] = {"key": receipt.key, "event_seq": receipt.event_seq, "replayed": not created}
    return result


def start(dataset_id, *, as_of=None, actor, idempotency_key):
    cutoff = as_of.isoformat() if hasattr(as_of, "isoformat") else as_of
    digest = _digest({"dataset_id": dataset_id, "cutoff": cutoff})
    with transaction.atomic():
        receipt, created = _receipt(actor, "start", idempotency_key, digest)
        if created:
            packet = build_packet(dataset_id, as_of)
            priority = _priority(packet["impact"])
            incident = HandoffIncident.objects.create(
                dataset_id=dataset_id, scope=packet["scope"], packet=packet, evidence_digest=_digest(packet),
                state="INVESTIGATING", priority=priority,
            )
            ReasoningJob.objects.create(incident=incident, task="investigator", input_revision=0, priority=priority)
            receipt.incident = incident
            receipt.event_seq = _record(incident, "investigation_queued", actor, {
                "dataset_id": dataset_id, "cutoff": packet["cutoff"], "evidence_digest": incident.evidence_digest,
                "priority": priority, "impact": packet["impact"], "mode": packet.get("mode", "hosted"),
            })
            receipt.save(update_fields=["incident", "event_seq"])
        return _result(receipt, created)


def review(incident_id, *, actor, role, services, decision, finding_revision, evidence_digest,
           idempotency_key, correction=None, rationale=""):
    if role not in ("sre", "owner"):
        raise HandoffError("forbidden", 403, "Finding review requires an SRE or scoped service owner.")
    if decision not in ("confirm", "correct", "decline"):
        raise HandoffError("invalid-field", 422, "Choose confirm, correct or decline.")
    if type(finding_revision) is not int or finding_revision < 1 or not isinstance(evidence_digest, str):
        raise HandoffError("invalid-field", 422, "Review the displayed finding revision and evidence digest.")
    if not isinstance(rationale, str) or len(rationale) > 2000:
        raise HandoffError("invalid-field", 422, "The review rationale must be at most 2000 characters.")
    if decision in ("correct", "decline") and not rationale.strip():
        raise HandoffError("invalid-field", 422, "Explain the correction or identify the missing evidence.")
    if decision != "correct" and correction is not None:
        raise HandoffError("invalid-field", 422, "A replacement finding requires a correction decision.")
    digest = _digest([decision, finding_revision, evidence_digest, correction, rationale])
    with transaction.atomic():
        owner_scope = (services or ()) if role == "owner" else None
        incident = _incident(incident_id, owner_scope, lock=True)
        receipt, created = _receipt(actor, "review:" + str(incident.pk), idempotency_key, digest)
        if not created:
            return _result(receipt, created)
        if ControlledRecovery.objects.filter(incident=incident).exists():
            raise HandoffError("invalid-transition", 409, "A controlled recovery already owns this reviewed proposal.")
        if incident.finding_revision != finding_revision or incident.evidence_digest != evidence_digest:
            raise HandoffError("stale-revision", 409, "The finding or evidence has changed. Reload for review.")
        if not incident.finding or (incident.review and decision == "confirm"):
            raise HandoffError("invalid-transition", 409, "There is no unreviewed finding to confirm.")
        if incident.state == "NO_INCIDENT":
            raise HandoffError("invalid-transition", 409, "This investigation found no incident to review.")
        if decision == "confirm" and incident.finding["status"] != "finding":
            raise HandoffError("invalid-transition", 409, "Resolve the missing evidence before confirming.")
        rules = incident.packet.get("mode") == "rules"
        if decision == "correct":
            if not isinstance(correction, dict) or correction.get("status") != "finding":
                raise HandoffError("invalid-field", 422, "Supply the supported replacement finding.")
            corrected = dict(correction)
            corrected.pop("provider", None)
            validate = validate_rules_finding if rules else validate_finding
            try:
                validate(corrected, incident.packet)
            except ReasoningFailure as exc:
                raise HandoffError("invalid-field", 422, "The corrected finding fails evidence validation.") from exc
            incident.finding = corrected
            incident.finding_revision += 1
        incident.jobs.filter(status__in=["queued", "running"]).update(
            status="superseded", lease_token=None, lease_until=None
        )
        incident.proposal = None
        old_priority = incident.priority
        incident.priority = _priority(incident.packet["impact"])
        incident.review = {
            "actor": actor, "role": role, "decision": decision, "rationale": rationale,
            "finding_revision": incident.finding_revision, "evidence_digest": evidence_digest,
            "reviewed_at": timezone.now().isoformat(),
        }
        if decision == "decline":
            incident.state = "NEEDS_REVIEW"
        elif rules:
            incident.state = "REVIEWED"
        else:
            ReasoningJob.objects.create(
                incident=incident, task="planner", input_revision=incident.finding_revision, priority=incident.priority
            )
            incident.state = "PLANNING"
        incident.save(update_fields=["finding", "finding_revision", "review", "state", "priority", "proposal"])
        receipt.incident = incident
        receipt.event_seq = _record(incident, "finding_reviewed", actor, {
            **incident.review, "finding": incident.finding, "prior_priority": old_priority,
            "priority": incident.priority, "impact": incident.packet["impact"],
        })
        receipt.save(update_fields=["incident", "event_seq"])
        return _result(receipt, created)


def _claim(incident_id):
    moment = timezone.now()
    eligible = Q(status="queued", available_at__lte=moment) | Q(status="running", lease_until__lte=moment)
    with transaction.atomic():
        jobs = ReasoningJob.objects.select_for_update(skip_locked=True).filter(eligible)
        if incident_id is not None:
            jobs = jobs.filter(incident_id=incident_id)
        job = jobs.order_by("priority", "queued_at", "pk").first()
        if job is None:
            return None
        job.attempts += 1
        job.status = "running"
        job.lease_token = uuid.uuid4()
        job.lease_until = moment + timedelta(seconds=LEASE_SECONDS)
        job.save(update_fields=["attempts", "status", "lease_token", "lease_until"])
        return job


def _reserve(claim):
    with transaction.atomic():
        incident = _incident(claim.incident_id, lock=True)
        job = ReasoningJob.objects.select_for_update().get(pk=claim.pk)
        if (job.lease_token != claim.lease_token or job.status != "running"
                or job.input_revision != incident.finding_revision):
            return None, 0, "stale-revision"
        if claim.attempts > MAX_ATTEMPTS:
            return None, 0, "attempt-limit"
        packet = dict(incident.packet)
        if packet.get("mode") == "rules":
            if job.task != "investigator":
                return None, 0, "unsupported-rules-role"
            _record(incident, "reasoning_started", job.task, {
                "job": job.pk, "attempt": job.attempts, "input_revision": job.input_revision,
                "reserved_tokens": 0, "reserved_seconds": 0, "adapter": "rules",
            })
            return packet, 0, ""
        if job.task == "planner":
            if not incident.review or incident.review["decision"] not in ("confirm", "correct"):
                return None, 0, "review-required"
            packet.update(reviewed_finding=incident.finding, finding_revision=incident.finding_revision,
                          review=incident.review)
        tokens = len(json.dumps(packet, ensure_ascii=True).encode("ascii")) + PROMPT_AND_OUTPUT_ALLOWANCE
        usage = {
            "steps": incident.usage.get("steps", 0) + 1,
            "tokens": incident.usage.get("tokens", 0) + tokens,
            "seconds": incident.usage.get("seconds", 0) + ATTEMPT_SECONDS,
        }
        if usage["steps"] > STEP_LIMIT or usage["tokens"] > TOKEN_LIMIT or usage["seconds"] > ACTIVE_SECONDS_LIMIT:
            return None, 0, "incident-budget-exhausted"
        incident.usage = usage
        incident.save(update_fields=["usage"])
        _record(incident, "reasoning_started", job.task, {
            "job": job.pk, "attempt": job.attempts, "input_revision": job.input_revision,
            "reserved_tokens": tokens, "reserved_seconds": ATTEMPT_SECONDS,
        })
        return packet, tokens, ""


def process_one(*, provider=None, incident_id=None):
    """Claim a task, call inference outside a transaction, publish only while the lease is valid."""
    claim = _claim(incident_id)
    if claim is None:
        return False
    packet, reservation, error = _reserve(claim)
    result = None
    metadata = {}
    retryable = False
    started = time.monotonic()
    if not error:
        rules = packet.get("mode") == "rules"
        if rules:
            metadata = {"adapter": "rules", "tokens_used": 0}
        try:
            if rules:
                result = {**validate_rules_finding(packet.get("rules_finding"), packet), "provider": metadata}
            else:
                result = propose(claim.task, packet, provider=provider)
                metadata = result.get("provider", {})
        except ReasoningFailure as exc:
            error = exc.code
            metadata.update(exc.metadata)
            retryable = exc.retryable

    with transaction.atomic():
        incident = _incident(claim.incident_id, lock=True)
        job = ReasoningJob.objects.select_for_update().get(pk=claim.pk)
        if reservation:
            used = metadata.get("tokens_used")
            if type(used) is int and (used > 0 or (used == 0 and not error)):
                incident.usage["tokens"] += used - reservation
            incident.usage["seconds"] += round(time.monotonic() - started, 3) - ATTEMPT_SECONDS
            incident.save(update_fields=["usage"])
        if job.lease_token != claim.lease_token or job.status != "running" or job.lease_until <= timezone.now():
            _record(incident, "reasoning_result_discarded", claim.task, {
                "job": job.pk, "attempt": claim.attempts, "provider": metadata, "reason": "lease-or-review-changed"
            })
            return True
        audit = {"job": job.pk, "task": job.task, "attempt": job.attempts, "input_revision": job.input_revision}
        if job.input_revision != incident.finding_revision:
            job.status = "superseded"
        elif error:
            job.error_code = error
            if retryable and job.attempts < MAX_ATTEMPTS:
                job.status = "queued"
                job.available_at = timezone.now() + timedelta(seconds=2 ** job.attempts)
            else:
                job.status = "failed"
                incident.state = "DEGRADED"
            audit["error_code"] = error
            audit["provider"] = metadata
        else:
            job.status = "finished"
            job.error_code = ""
            audit["result"] = result
            if job.task == "investigator":
                incident.finding_revision += 1
                incident.finding = result
                incident.state = FINDING_STATES[result["status"]]
            elif result["status"] == "proposal":
                incident.proposal = {
                    **result, "finding_revision": incident.finding_revision, "review": incident.review,
                    "evidence_digest": incident.evidence_digest,
                }
                incident.state = "PROPOSED"
            else:
                incident.state = "NEEDS_REVIEW"
        job.lease_token = None
        job.lease_until = None
        job.save(update_fields=["status", "lease_token", "lease_until", "error_code", "available_at"])
        incident.save(update_fields=["finding_revision", "state", "finding", "proposal"])
        _record(incident, "reasoning_" + job.status, job.task, {
            **audit, "finding_revision": incident.finding_revision, "evidence_digest": incident.evidence_digest,
        })
    return True
