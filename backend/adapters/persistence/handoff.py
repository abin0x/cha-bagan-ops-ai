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
from adapters.persistence import automation
from adapters.persistence.lesson_retrieval import retrieve_guidance, guidance_current
from adapters.persistence.event_store import PostgresAuditStore
from adapters.persistence.learning import correction_proof, review_advice, review_summary
from adapters.persistence.merchant_incidents import merchant_projection
from adapters.persistence.models import ControlledRecovery, EventRecord, HandoffIncident, HandoffReceipt, LessonLookup, ReasoningJob
from adapters.platform_tracing import span
from adapters.reasoning.contracts import validate_rules_finding
from adapters.reasoning.fault import FaultReasoning
from adapters.reasoning.measurement import pin_cohorts, fallback_inputs
from adapters.reasoning.rules import RulesReasoning
from adapters.reasoning.scripted import ScriptedRecovery
from adapters.reasoning.workflow import ReasoningFailure, propose, validate_finding, _public_context
from config.container import container
from core.domain.events import NewEvent
from core.lifecycle import phases
from core.reasoning.contract import ReasoningRequest, check_output


MAX_ATTEMPTS = 3
LEASE_SECONDS = 120
STEP_LIMIT, TOKEN_LIMIT, ACTIVE_SECONDS_LIMIT = 12, 60_000, 300
# Conservatively reserve bytes as tokens plus space for role instructions, schema and output.
PROMPT_AND_OUTPUT_ALLOWANCE = 6_000
ATTEMPT_SECONDS = 30
RETRY_WINDOW_SECONDS = 120
CONTROLLED_DATASET = "corrected/scenario-A"
FAULT_DATASET = "agentic/scenario-R"
FAULT_SOURCE_INCIDENT = "INC-R01"
FAULT_REPEAT_LIMIT = 2
ROUTING_POLICY = "luna-sol-v1"
FALLBACK_TASK = "investigator_sol"
RECOVERABLE_OUTPUT = {
    "invalid_json", "invalid_output_fields", "invalid_output_value", "invalid_citations", "unknown_evidence",
    "change_not_applied", "superseded_or_ambiguous_change", "missing_summary", "missing_evidence_question",
    "unsupported_change", "missing_impact_citation", "unsupported_owner_or_alternative", "missing_symptom_evidence",
    "unsupported_no_incident", "provider_incomplete", "provider_invalid_response", "invalid_evidence_query",
    "unsupported_field_mechanism", "insufficient_current_impact",
}
FINDING_STATES = {"finding": "AWAITING_REVIEW", "needs_evidence": "NEEDS_REVIEW", "no_incident": "NO_INCIDENT"}
# The facts a plan request carries, as the diagnosis saved with the evidence names them.
PLAN_FACTS = ("status", "confidence", "cause", "amplifiers", "ruled_out", "gaps", "question", "rollback_target",
              "prior_remediation", "repeat_allowed", "mechanism_confidence", "change_status", "outcome_note",
              "candidates", "latent_risks")


class HandoffError(Exception):
    def __init__(self, code, status, message):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message


class ReceiptConflict(HandoffError):
    def __init__(self, receipt_id):
        super().__init__("idempotency-conflict", 409, "This key already identifies different arguments.")
        self.receipt_id = receipt_id


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _priority(impact):
    # Demo policy operates on covered five-minute observations, independently of paging.
    if impact["coverage"] >= 1 and impact["eligible"] >= 100 and impact["failed"] * 10 >= impact["eligible"]:
        return "P1"
    return "P2"


def change_phase(incident, target, *, reason=""):
    """The one place the running state of an incident is assigned.

    The lifecycle table decides: a move it does not allow raises the wrong-status
    conflict and leaves the incident as it was. An allowed move is kept on the incident
    until `_record` stores it with the next event of the same transaction.
    """
    source = incident.state or None
    if source == target:
        return
    try:
        move = phases.decide(source, target)
    except phases.PhaseMoveRefused as refused:
        raise HandoffError("invalid-transition", 409, str(refused)) from None
    reason = reason if isinstance(reason, str) else ""
    if move.needs_reason and not reason.strip():
        raise ValueError(f"the move from {source} to {target} needs a reason")
    incident.state = target
    incident.pending_moves = [*getattr(incident, "pending_moves", ()), phases.describe(move, reason)]


def _record(incident, kind, actor, payload):
    stream = str(incident.pk)
    store = PostgresAuditStore()
    previous = store.stream_version(stream)
    lifecycle = phases.snapshot(incident.state)
    if getattr(incident, "pending_moves", None):
        lifecycle["moves"], incident.pending_moves = incident.pending_moves, []
    event = NewEvent(kind, actor, timezone.now(), {**payload, "lifecycle": lifecycle})
    return store.append(stream, previous, [event])[0].version


def _admit(incident, source, stage, *, job=None, reviewer=None):
    admission = {
        "source": source, "stage": stage, "finding_revision": incident.finding_revision,
        "evidence_digest": incident.evidence_digest, "finding_digest": _digest(incident.finding),
        "job": job.pk if job else None, "reviewer": reviewer, "validator": "grounded-finding-v1",
    }
    incident.usage["admission"] = admission
    ReasoningJob.objects.get_or_create(incident=incident, task="planner", input_revision=incident.finding_revision,
                                       defaults={"priority": incident.priority})
    change_phase(incident, "PLANNING")
    _record(incident, "finding_admitted", reviewer or stage, admission)


def _schedule_fallback(incident, job, reason, finding):
    updated, context = fallback_inputs(incident.packet, reason, finding)
    if "measurement" in context:
        if updated is not incident.packet:
            previous_digest = incident.evidence_digest
            _record(incident, "evidence_snapshot_superseded", "investigator", {
                "previous_evidence_digest": previous_digest, "packet": incident.packet,
                "input_revision": job.input_revision,
            })
            incident.packet = updated
            incident.evidence_digest = _digest(incident.packet)
            context["measurement"]["previous_evidence_digest"] = previous_digest
            context["measurement"]["evidence_digest"] = incident.evidence_digest
        _record(incident, "measurement_completed", "investigator", context["measurement"])
    incident.usage["fallback_context"] = context
    ReasoningJob.objects.get_or_create(incident=incident, task=FALLBACK_TASK, input_revision=job.input_revision,
                                       defaults={"priority": incident.priority})
    change_phase(incident, "INVESTIGATING")
    _record(incident, "investigation_escalated", "luna", {
        "reason": reason, "from_job": job.pk, "evidence_digest": incident.evidence_digest,
        "input_revision": job.input_revision, "question": context["question"],
    })


def reopen_investigation(incident, packet, *, failed_effect_id, blocked_action_digest):
    """Start a new revision inside the caller's locked recovery transaction."""
    failed_effect_id = str(failed_effect_id)
    if incident.usage.get("failed_effect_id") == failed_effect_id:
        return
    change_phase(incident, "INVESTIGATING", reason="verification-failed")
    _record(incident, "investigation_reopened", "verifier", {
        "failed_effect_id": failed_effect_id, "blocked_action_digest": blocked_action_digest,
        "previous_finding_revision": incident.finding_revision, "previous_evidence_digest": incident.evidence_digest,
        "previous_packet": incident.packet, "previous_finding": incident.finding, "previous_review": incident.review,
        "previous_proposal": incident.proposal, "previous_admission": incident.usage.get("admission"),
    })
    incident.jobs.filter(status__in=("queued", "running")).update(status="superseded", lease_token=None, lease_until=None)
    incident.usage.pop("admission", None)
    incident.usage.pop("fallback_context", None)
    incident.usage.update(routing_policy=ROUTING_POLICY, failed_effect_id=failed_effect_id)
    incident.finding_revision += 1
    incident.packet = packet
    incident.evidence_digest = _digest(packet)
    incident.finding = incident.review = incident.proposal = None
    incident.priority = _priority(packet["impact"])
    incident.save(update_fields=["packet", "evidence_digest", "finding_revision", "finding", "review", "proposal",
                                 "priority", "state", "usage"])
    ReasoningJob.objects.create(incident=incident, task="investigator", input_revision=incident.finding_revision,
                                priority=incident.priority)


def _scope(services, merchants=()):
    queryset = HandoffIncident.objects.all()
    if services is not None:
        permitted = Q(scope__in=services)
        for service, merchant in merchants:
            permitted |= Q(scope=service, packet__has_key="linked_parent",
                           packet__investigation_scope={"kind": "merchant", "service": service, "merchant": merchant},
                           packet__merchant_impact__contains=[{"merchant": merchant}]) & ~Q(packet__linked_parent=None)
        queryset = queryset.filter(permitted)
    return queryset


def _incident(incident_id, services=None, *, merchants=(), lock=False):
    try:
        key = uuid.UUID(str(incident_id))
    except (ValueError, TypeError):
        raise HandoffError("not-found", 404, "Unknown incident.") from None
    queryset = _scope(services, merchants)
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
        "investigation_mode": "fault_replay" if incident.packet.get("mode") == "fault" else incident.packet.get("mode", "hosted"),
        "state": incident.state,
        **phases.snapshot(incident.state),
        "priority": incident.priority,
        "finding_revision": incident.finding_revision,
    }


def list_incidents(*, services=None, merchants=()):
    return [merchant_projection(row, detail=False) if services is not None and row.scope not in services
            else {**_summary(row), "investigation_scope": row.packet.get("investigation_scope")}
            for row in _scope(services, merchants).order_by("-created_at")]


def detail(incident_id, *, services=None, merchants=()):
    # Read projection, jobs and timeline from one consistent version on both replicas.
    with transaction.atomic():
        incident = _incident(incident_id, services, merchants=merchants, lock=True)
        if services is not None and incident.scope not in services:
            return merchant_projection(incident)
        recovery = ControlledRecovery.objects.filter(incident=incident).first()
        return {
            **_summary(incident),
            "evidence_digest": incident.evidence_digest,
            "evidence": incident.packet["evidence"],
            "gaps": incident.packet.get("gaps", []),
            "merchant_impact": incident.packet.get("merchant_impact"),
            "linked_parent": incident.packet.get("linked_parent"),
            "investigation_scope": incident.packet.get("investigation_scope"),
            "merchant_investigations": incident.usage.get("merchant_investigations", []),
            "diagnosis": incident.packet.get("diagnosis") if incident.finding else None,
            "finding": incident.finding,
            "review": incident.review,
            "admission": incident.usage.get("admission"),
            "routing_policy": incident.usage.get("routing_policy"),
            "review_advice": incident.usage.get("review_advice") if incident.finding else None,
            "post_incident_review": review_summary(incident, recovery),
            "proposal": incident.proposal,
            "proposal_digest": _digest(incident.proposal) if incident.proposal else None,
            "controlled_recovery_enabled": incident.packet.get("mode", "hosted") == "hosted"
            and bool(settings.CONTROLLED_RECOVERY_ROOT)
            and incident.dataset_id == CONTROLLED_DATASET,
            "recovery": {
                **recovery.details, "status": incident.state, "plan_revision": recovery.plan_revision,
                "plan_digest": recovery.plan_digest, "effect_id": str(recovery.effect_id),
            } if recovery else None,
            "usage": incident.usage,
            "lesson_lookups": list(LessonLookup.objects.filter(job__incident=incident).order_by("at").values(
                "id", "job_id", "attempt", "snapshot_digest", "cutoff", "details"
            )),
            "jobs": list(incident.jobs.order_by("id").values(
                "id", "task", "input_revision", "priority", "status", "attempts", "error_code"
            )),
            "history": list(EventRecord.objects.filter(stream_id=str(incident.pk)).values(
                "version", "type", "actor", "occurred_at", "payload"
            )),
        }


@transaction.atomic
def record_command_attempt(receipt_id, kind):
    receipt = HandoffReceipt.objects.select_for_update().get(pk=receipt_id)
    stream = f"command-attempts:{receipt.pk}"
    audit = PostgresAuditStore()
    audit.append(stream, audit.stream_version(stream), [NewEvent(kind, receipt.actor, timezone.now(), {
        "incident_id": str(receipt.incident_id), "accepted_event_seq": receipt.event_seq,
    })])


def _receipt(actor, route, key, digest):
    if not isinstance(key, str) or not key.strip() or len(key) > 200:
        raise HandoffError("invalid-field", 422, "Supply an idempotency key with at most 200 characters.")
    row, created = HandoffReceipt.objects.get_or_create(
        actor=actor, route=route, key=key, defaults={"digest": digest}
    )
    if row.digest != digest:
        raise ReceiptConflict(row.pk)
    if not created:
        record_command_attempt(row.pk, "action_replayed")
    return row, created


def _result(receipt, created):
    result = detail(receipt.incident_id)
    result["receipt"] = {"key": receipt.key, "event_seq": receipt.event_seq, "replayed": not created}
    return result


def start(dataset_id, *, as_of=None, actor, idempotency_key, reuse_prior_review=True, reasoning_mode=None):
    cutoff = as_of.isoformat() if hasattr(as_of, "isoformat") else as_of
    intent = {"dataset_id": dataset_id, "cutoff": cutoff}
    if reasoning_mode not in (None, "hosted", "baseline", "rules", "scripted"):
        raise HandoffError("invalid-field", 422, "Choose hosted, baseline, rules or scripted reasoning.")
    if reasoning_mode:
        intent["reasoning_mode"] = reasoning_mode
    if not reuse_prior_review:
        intent["reuse_prior_review"] = False
    digest = _digest(intent)
    with transaction.atomic():
        receipt, created = _receipt(actor, "start", idempotency_key, digest)
        if created:
            fault_run = dataset_id == FAULT_DATASET
            source_dataset = CONTROLLED_DATASET if fault_run else dataset_id
            packet = (build_packet(source_dataset, as_of, raw_only=True) if reasoning_mode == "hosted" else
                      build_packet(source_dataset, as_of))
            if reasoning_mode == "scripted":
                script = json.loads((settings.BASE_DIR / "fixtures/agentic/corrected-a-routing.json").read_text(encoding="utf-8"))
                if dataset_id != script["dataset"] or packet["cutoff"] != script["cutoff"]:
                    raise HandoffError("unsupported-demo-snapshot", 422, "Use corrected/scenario-A at its default cutoff.")
                packet.update(mode="scripted", scripted_answers=script["responses"])
            if fault_run and reasoning_mode:
                raise HandoffError("invalid-field", 422, "Case R runs the fault replay.")
            if reasoning_mode == "rules" and packet.get("mode") != "rules":
                raise HandoffError("invalid-field", 422, "This dataset has no saved rules investigation.")
            if reasoning_mode == "baseline" and packet.get("mode") == "rules":
                raise HandoffError("invalid-field", 422, "The historical hosted baseline uses compact datasets.")
            if fault_run:
                ports = container().ports
                faults = FaultReasoning(settings.BASE_DIR / ports.faults_file)
                vectors = faults.snapshot()
                if not vectors:
                    raise HandoffError("fault-fixture-unavailable", 503, "The Case R fixture cannot be read safely.")
                packet.update(mode="fault_replay", fault_replay={
                    "source": ports.faults_file, "source_digest": faults.digest, "vector_count": len(faults),
                    "allowed_actions": ports.allowed_actions, "repeat_limit": FAULT_REPEAT_LIMIT, "vectors": vectors,
                })
            priority = _priority(packet["impact"])
            usage = {}
            if not fault_run and packet.get("mode", "hosted") in {"hosted", "scripted"} and reasoning_mode != "baseline":
                usage["routing_policy"] = ROUTING_POLICY
                cohorts = pin_cohorts(packet)
                if cohorts:
                    packet["pinned_cohorts"] = cohorts
            if packet.get("learning_policy") and packet.get("rules_finding"):
                usage["review_advice"] = review_advice(packet, reuse_prior_review)
            incident = HandoffIncident(
                dataset_id=dataset_id, scope=packet["scope"], packet=packet, evidence_digest=_digest(packet),
                priority=priority, usage=usage,
            )
            change_phase(incident, "INVESTIGATING")
            incident.save(force_insert=True)
            ReasoningJob.objects.create(incident=incident, task="fault_replay" if fault_run else "investigator",
                                        input_revision=0, priority=priority)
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
        if ControlledRecovery.objects.filter(incident=incident).exclude(details__has_key="failed_recovery").exists():
            raise HandoffError("invalid-transition", 409, "A controlled recovery already owns this reviewed proposal.")
        if incident.finding_revision != finding_revision or incident.evidence_digest != evidence_digest:
            raise HandoffError("stale-revision", 409, "The finding or evidence has changed. Reload for review.")
        if not incident.finding or (incident.review and decision == "confirm"):
            raise HandoffError("invalid-transition", 409, "There is no unreviewed finding to confirm.")
        if incident.state == "NO_INCIDENT":
            raise HandoffError("invalid-transition", 409, "This investigation found no incident to review.")
        manual = incident.state == "DEGRADED" or (incident.review or {}).get("mode") == "manual"
        if manual and decision == "confirm":
            raise HandoffError("invalid-transition", 409, "Record an evidence-backed correction or decline manual review.")
        if decision == "confirm" and incident.finding["status"] != "finding":
            raise HandoffError("invalid-transition", 409, "Resolve the missing evidence before confirming.")
        rules = incident.packet.get("mode") == "rules"
        previous_finding = None
        lesson = None
        if decision == "correct":
            if not isinstance(correction, dict) or correction.get("status") != "finding":
                raise HandoffError("invalid-field", 422, "Supply the supported replacement finding.")
            corrected = dict(correction)
            corrected.pop("provider", None)
            if rules and corrected.get("owner") == "":
                corrected["owner"] = None       # no owner established is stated as null, never as a blank
            validate = validate_rules_finding if rules else validate_finding
            try:
                evidence = incident.packet
                if not rules and incident.usage.get("routing_policy") == ROUTING_POLICY and not manual:
                    evidence = {**evidence, "routing_stage": "human"}
                validate(corrected, evidence)
            except ReasoningFailure as exc:
                raise HandoffError("invalid-field", 422, "The corrected finding fails evidence validation.") from exc
            previous_finding = incident.finding
            prior_content = {key: value for key, value in previous_finding.items() if key != "provider"}
            if rules and corrected != prior_content:
                lesson = correction_proof(incident.packet, corrected)
            incident.finding = corrected
            incident.finding_revision += 1
        admitted = incident.usage.get("admission")
        confirming_direct = bool(admitted and admitted["finding_revision"] == finding_revision and decision == "confirm")
        if not confirming_direct:
            incident.jobs.filter(status__in=["queued", "running"]).update(
                status="superseded", lease_token=None, lease_until=None
            )
        if not confirming_direct:
            incident.proposal = None
        old_priority = incident.priority
        incident.priority = _priority(incident.packet["impact"])
        incident.review = {
            "actor": actor, "role": role, "decision": decision, "rationale": rationale,
            "finding_revision": incident.finding_revision, "evidence_digest": evidence_digest,
            "reviewed_at": timezone.now().isoformat(),
        }
        if lesson:
            incident.review["lesson"] = lesson
        if manual:
            incident.review["mode"] = "manual"
        if decision == "decline":
            incident.usage.pop("admission", None)
            change_phase(incident, "NEEDS_REVIEW", reason=rationale)
        elif manual:
            change_phase(incident, "REVIEWED")
        elif not confirming_direct:
            if incident.usage.get("routing_policy") == ROUTING_POLICY:
                _admit(incident, "human", "human", reviewer=actor)
            else:
                ReasoningJob.objects.create(
                    incident=incident, task="planner", input_revision=incident.finding_revision,
                    priority=incident.priority
                )
                change_phase(incident, "PLANNING")
        incident.save(update_fields=["finding", "finding_revision", "review", "state", "priority", "proposal", "usage"])
        receipt.incident = incident
        review_event = {
            **incident.review, "finding": incident.finding, "prior_priority": old_priority,
            "priority": incident.priority, "impact": incident.packet["impact"],
        }
        if previous_finding is not None:
            review_event["previous_finding"] = previous_finding
        if decision != "decline":
            # Evaluated now and recorded with the review; the release evaluates it again.
            from adapters.persistence import safety_gate      # imports this module's errors
            review_event["safety"] = safety_gate.review_record(
                incident.dataset_id, incident.packet.get("cutoff"), automation.paused(incident), packet=incident.packet)
        receipt.event_seq = _record(incident, "finding_reviewed", actor, review_event)
        receipt.save(update_fields=["incident", "event_seq"])
        return _result(receipt, created)


def _claim(incident_id):
    if automation.paused():
        return None
    moment = timezone.now()
    eligible = Q(status="queued", available_at__lte=moment) | Q(status="running", lease_until__lte=moment)
    with transaction.atomic():
        jobs = ReasoningJob.objects.select_for_update(of=("self",), skip_locked=True).filter(
            eligible, incident__automation_paused=False,
        )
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


def _reserve(claim, guidance=None, *, prepare=False):
    with transaction.atomic():
        incident = _incident(claim.incident_id, lock=True)
        job = ReasoningJob.objects.select_for_update().get(pk=claim.pk)
        if (job.lease_token != claim.lease_token or job.status != "running" or job.lease_until <= timezone.now()
                or job.input_revision != incident.finding_revision):
            return None, 0, "stale-revision"
        if automation.paused(incident, lock=True):
            return None, 0, "automation-paused"
        binding = automation.binding(incident, lock=True)
        if getattr(claim, "automation_binding", binding) != binding:
            return None, 0, "automation-paused"
        claim.automation_binding = binding
        claim.snapshot_digest = incident.evidence_digest
        if claim.attempts > MAX_ATTEMPTS:
            return None, 0, "attempt-limit"
        packet = dict(incident.packet)
        routed = incident.usage.get("routing_policy") == ROUTING_POLICY
        if routed:
            packet["routing_stage"] = ("sol" if job.task == FALLBACK_TASK else
                                       "planner" if job.task == "planner" else "luna")
            packet["reasoning_role"] = "planner" if job.task == "planner" else "investigator"
            if job.task == FALLBACK_TASK:
                if EventRecord.objects.filter(stream_id=str(incident.pk), type="reasoning_started",
                                              payload__job=job.pk, payload__attempt__lt=job.attempts).exists():
                    return None, 0, "sol-attempt-spent"
                packet["fallback_context"] = incident.usage.get("fallback_context", {})
            packet["guidance"] = guidance or {}
        rules = packet.get("mode") == "rules"
        if rules and job.task not in ("investigator", "planner"):
            return None, 0, "unsupported-rules-role"
        if not rules and (job.queued_at + timedelta(seconds=RETRY_WINDOW_SECONDS)
                          < timezone.now() + timedelta(seconds=ATTEMPT_SECONDS)):
            return None, 0, "retry-window-exhausted"
        if job.task == "planner":
            admission = incident.usage.get("admission") or {}
            if routed:
                if (admission.get("finding_revision") != job.input_revision or
                        admission.get("evidence_digest") != incident.evidence_digest or
                        admission.get("finding_digest") != _digest(incident.finding)):
                    return None, 0, "admission-stale"
                packet["admission"] = admission
            elif not incident.review or incident.review["decision"] not in ("confirm", "correct"):
                return None, 0, "review-required"
            packet.update(reviewed_finding=incident.finding, finding_revision=incident.finding_revision,
                          review=incident.review)
        if rules:
            _record(incident, "reasoning_started", job.task, {
                "job": job.pk, "attempt": job.attempts, "input_revision": job.input_revision,
                "reserved_tokens": 0, "reserved_seconds": 0, "adapter": "rules",
            })
            return packet, 0, ""
        if prepare and routed:
            if incident.usage.get("steps", 0) >= STEP_LIMIT:
                return None, 0, "incident-budget-exhausted"
            return packet, 0, ""
        if guidance and not guidance_current(guidance, lock=True):
            return None, 0, "guidance-revoked"
        try:
            wire = _public_context("planner" if job.task == "planner" else "investigator", packet)
        except ReasoningFailure as exc:
            return None, 0, exc.code
        tokens = len(json.dumps(wire, ensure_ascii=True).encode("ascii")) + PROMPT_AND_OUTPUT_ALLOWANCE
        claim.delivered_lesson_ids = [item["lesson_version_id"] for item in wire.get("guidance", [])]
        usage = {
            **incident.usage,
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
            "stage": packet.get("routing_stage"), "lookup_id": (guidance or {}).get("lookup_id"),
            "retrieval_mode": (guidance or {}).get("mode"), "retrieval_reason": (guidance or {}).get("reason"),
        })
        return packet, tokens, ""


def _retry_delay(job, provider, retryable, now):
    if not retryable or job.attempts >= MAX_ATTEMPTS:
        return None
    remaining = (job.queued_at - now).total_seconds() + RETRY_WINDOW_SECONDS - ATTEMPT_SECONDS
    delay = max(2 ** job.attempts, provider.get("retry_after_seconds", 0))
    return delay if delay <= remaining else None


def _manual_review(incident, job, reason):
    followup = {"mode": "manual_review", "reason": reason, "evidence_digest": incident.evidence_digest}
    if job.task in ("investigator", FALLBACK_TASK):
        finding = {
            "status": "needs_evidence",
            "summary": "The Investigator could not verify an attribution. An operator must review the saved evidence.",
            "owner": "", "alternative": "", "change_ids": [],
            "evidence_ids": [row["id"] for row in incident.packet["evidence"] if row["kind"] == "impact"],
            "missing_evidence": "Review the measured impact and identify the evidence supporting the cause.",
        }
        incident.finding = {**validate_finding(finding, incident.packet), "provider": {"adapter": "manual_review"}}
        incident.finding_revision += 1
    return followup


def _plan_request(incident_id, packet):
    """What the deterministic planner may rely on: the diagnosis saved with the evidence at
    its cutoff, for as long as the reviewed finding names the changes that diagnosis attributed.
    Nothing is read again from the telemetry source."""
    finding = packet["reviewed_finding"]
    saved = (packet.get("diagnosis") or {}).get("attribution")
    facts = {key: (saved or {}).get(key) for key in PLAN_FACTS}
    facts["flagged_untrusted_text"] = [flag["ref"]["id"] for flag in (saved or {}).get("untrusted_instructions", ())]
    attributed = [field["change_id"] for field in (facts["cause"] or {}).get("fields", ())]
    if saved is None:
        facts["status"] = "not saved with this evidence"
    elif set(finding["change_ids"]) != set(attributed):
        # A reviewer may name other changes. No previous value was checked for them, so the
        # plan cannot be a revert: the adapter is told the attribution is not the diagnosed one.
        facts["status"] = (f"corrected by the reviewer to {', '.join(finding['change_ids']) or 'no change'}, "
                           f"which the saved diagnosis did not attribute (it attributed "
                           f"{', '.join(attributed) or 'no change'})")
    return ReasoningRequest(
        task="propose_plan", incident_id=incident_id, dataset_id=packet["dataset_id"], facts=facts,
        evidence_ids=tuple(finding["evidence_ids"]), allowed_actions=tuple(container().ports.allowed_actions),
    )


def _rules_proposal(incident_id, packet):
    """Plan a reviewed rules finding with the deterministic adapter. Rules mode asks neither a
    model nor the configured adapter, and an answer is used only after the output check."""
    request = _plan_request(incident_id, packet)
    output = RulesReasoning().propose(request)
    if not output.available:
        return {"status": "plan_unavailable", "failure": output.failure}
    checked = check_output(output.raw, request)
    if not checked.accepted:
        return {"status": "plan_rejected", "violations": [
            {"layer": item.layer, "code": item.code, "detail": item.detail} for item in checked.violations]}
    plan = checked.proposal
    changes = [{"field": plan.field, "to_value": plan.to_value}] if plan.field is not None else []
    changes.extend(plan.additional_changes)
    rows = {row["id"]: row for row in packet["evidence"]}
    attributed = {field["field"]: field for field in (request.facts["cause"] or {}).get("fields", ())}
    patch = []
    for change in changes:
        source = attributed[change["field"]]
        row = rows.get(source["change_id"], {})
        patch.append({
            "change_id": source["change_id"], "target": plan.target, "field": change["field"],
            "from_value": source["current_value"], "to_value": change["to_value"],
            "base_revision": source["commit_sha"], "repository": row.get("repository"),
            "path": row.get("path"), "object_kind": row.get("object_kind"),
        })
    return {
        "status": "proposal", "action": plan.action, "summary": plan.rationale, "target": plan.target,
        "evidence_ids": list(plan.evidence), "change_ids": [item["change_id"] for item in patch], "patch": patch,
        "plan": {
            "ladder_level": plan.ladder_level, "action": plan.action, "target": plan.target, "field": plan.field,
            "to_value": plan.to_value, "additional_changes": [dict(item) for item in plan.additional_changes],
            "evidence": list(plan.evidence), "rationale": plan.rationale, "idempotency_key": plan.idempotency_key,
        },
        "finding_revision": packet["finding_revision"],
    }


def _fault_policy(packet):
    if packet.get("mode") == "fault":
        vectors = packet["fault_responses"]
        return {"vectors": vectors, "vector_count": len(vectors), "source_digest": _digest(vectors),
                "allowed_actions": packet["fault_actions"], "repeat_limit": FAULT_REPEAT_LIMIT}
    return packet["fault_replay"]


def _fault_input(policy, position):
    vectors = policy.get("vectors")
    if vectors is not None:
        if 0 <= position < len(vectors):
            return vectors[position]["id"], vectors[position]["raw"], ""
        return "", "", "fault_source_exhausted"
    adapter = FaultReasoning(settings.BASE_DIR / policy["source"])
    if adapter.digest != policy["source_digest"]:
        return "", "", "fault-source-changed"
    key, output = adapter.step(position)
    return key, output.raw, "" if output.available else output.failure


def _count_proposal(counts, proposal):
    fingerprint = proposal.fingerprint()
    if fingerprint not in counts:
        additional = sorted((item["field"], item["to_value"]) for item in proposal.additional_changes)
        legacy = [proposal.action, proposal.target, proposal.field or "", proposal.to_value or "", additional]
        key = hashlib.sha256(json.dumps(legacy, separators=(",", ":")).encode()).hexdigest()[:16]
        counts[fingerprint] = counts.pop(key, 0)
    counts[fingerprint] += 1
    return fingerprint


def _process_fault_replay(claim):
    """Check one simulated response and save its verdict with the replay cursor."""
    with transaction.atomic():
        incident = _incident(claim.incident_id, lock=True)
        job = ReasoningJob.objects.select_for_update().get(pk=claim.pk)
        if (job.lease_token != claim.lease_token or job.status != "running"
                or job.lease_until <= timezone.now() or job.input_revision != incident.finding_revision):
            return True
        if automation.paused(incident, lock=True):
            _defer_for_operator(job, incident)
            return True
        policy = _fault_policy(incident.packet)
        replay = dict(incident.usage.get("fault_replay", {}))
        position = replay.get("position", replay.get("processed", 0))
        counts = replay.get("plans", replay.get("fingerprints", {}))
        vector, raw, terminal = _fault_input(policy, position)
        if not terminal and job.attempts > STEP_LIMIT:
            terminal = "step-limit"
        if not terminal:
            request = ReasoningRequest(
                task="propose_plan", incident_id=FAULT_SOURCE_INCIDENT, dataset_id=incident.packet["dataset_id"],
                facts={}, evidence_ids=tuple(row["id"] for row in incident.packet["evidence"]),
                allowed_actions=tuple(policy["allowed_actions"]), attempt=job.attempts,
            )
            checked = check_output(raw, request)
            guards = [{"layer": violation.layer, "code": violation.code} for violation in checked.violations]
            fingerprint = None
            if checked.proposal:
                fingerprint = _count_proposal(counts, checked.proposal)
                if counts[fingerprint] > policy["repeat_limit"]:
                    terminal = "identical-plan-limit"
                    guards.append({"layer": "budget", "code": terminal})
            position += 1
            _record(incident, "fault_output_checked", job.task, {
                "vector": vector, "position": position, "guards": guards,
                "decision": "rejected" if guards else "held-for-simulation", "fingerprint": fingerprint,
                "effects": 0,
            })
            if position == policy["vector_count"] and not terminal:
                terminal = "fault-replay-complete"
        replay.update(position=position, plans=counts)
        if terminal:
            change_phase(incident, "NEEDS_REVIEW", reason=terminal)
            job.status = "finished" if terminal in {"identical-plan-limit", "fault-replay-complete"} else "failed"
            job.error_code = terminal
            replay.update(stop_reason=terminal, skipped_vectors=max(0, policy["vector_count"] - position))
            _record(incident, "fault_replay_escalated", job.task, {
                "reason": terminal, "checked_vectors": position, "skipped_vectors": replay["skipped_vectors"],
                "repeat_limit": policy["repeat_limit"], "evidence_digest": incident.evidence_digest,
                "fault_source_digest": policy["source_digest"], "effects": 0,
            })
        else:
            job.status = "queued"
            job.available_at = timezone.now()
        incident.usage = {**incident.usage, "fault_replay": replay}
        job.lease_token = None
        job.lease_until = None
        job.save(update_fields=["status", "lease_token", "lease_until", "error_code", "available_at"])
        incident.save(update_fields=["usage", "state"])
        return True


def _defer_for_operator(job, incident, *, attempted=False):
    if not attempted:
        job.attempts -= 1
    job.status = "queued"
    job.lease_token = job.lease_until = None
    job.save(update_fields=["attempts", "status", "lease_token", "lease_until"])
    _record(incident, "automation_held_reasoning", job.task, {"job": job.pk, "attempt_recorded": attempted})


@span("stage.decide")
def process_one(*, provider=None, incident_id=None):
    """Claim a task, call inference outside a transaction, publish only while the lease is valid."""
    claim = _claim(incident_id)
    if claim is None:
        return False
    if claim.task == "fault_replay":
        return _process_fault_replay(claim)
    packet, reservation, error = _reserve(claim, prepare=True)
    guidance = {}
    if not error and packet.get("routing_stage"):
        guidance = retrieve_guidance(job_id=claim.pk, attempt=claim.attempts, packet=packet)
        packet, reservation, error = _reserve(claim, guidance)
    result = None
    metadata = {}
    retryable = False
    dispatched = False
    started = time.monotonic()
    if not error:
        rules = packet.get("mode") == "rules"
        if rules:
            metadata = {"adapter": "rules", "tokens_used": 0}
        try:
            if rules and claim.task == "planner":
                result = {**_rules_proposal(str(claim.incident_id), packet), "provider": metadata}
            elif rules:
                result = {**validate_rules_finding(packet.get("rules_finding"), packet), "provider": metadata}
            else:
                with span(f"model.{claim.task}"):
                    dispatched = True
                    if packet.get("mode") == "scripted":
                        provider = ScriptedRecovery(packet["scripted_answers"])
                    result = propose("investigator" if claim.task == FALLBACK_TASK else claim.task, packet,
                                     provider=provider)
                metadata = result.get("provider", {})
        except ReasoningFailure as exc:
            error = exc.code
            metadata.update(exc.metadata)
            retryable = exc.retryable

    with transaction.atomic():
        incident = _incident(claim.incident_id, lock=True)
        job = ReasoningJob.objects.select_for_update().get(pk=claim.pk)
        routed = incident.usage.get("routing_policy") == ROUTING_POLICY
        stage = (packet or {}).get("routing_stage") or claim.task
        current_lease = (job.lease_token == claim.lease_token and job.status == "running" and
                         job.lease_until > timezone.now())
        stopped = automation.paused(incident, lock=True)
        binding = getattr(claim, "automation_binding", None)
        changed = binding is not None and binding != automation.binding(incident, lock=True)
        revoked = bool(guidance.get("lessons")) and not guidance_current(guidance, lock=True)
        if dispatched and error == "provider_not_configured":
            _record(incident, "model_not_dispatched", claim.task, {
                "job": job.pk, "attempt": claim.attempts, "stage": stage, "reason": error,
            })
        elif dispatched:
            verdict = error or "valid"
            if not current_lease or job.input_revision != incident.finding_revision:
                verdict = "discarded-stale"
            elif stopped or changed or revoked:
                verdict = "discarded-held"
            _record(incident, "model_attempt_receipt", claim.task, {
                "job": job.pk, "attempt": claim.attempts, "input_revision": job.input_revision,
                "stage": stage, "model": metadata.get("model"), "provider": metadata,
                "elapsed_ms": round((time.monotonic() - started) * 1000),
                "result_status": (result or {}).get("status"),
                "verdict": verdict, "evidence_digest": getattr(claim, "snapshot_digest", incident.evidence_digest),
                "lookup_id": guidance.get("lookup_id"), "delivered_lesson_ids": claim.delivered_lesson_ids,
                "retrieval_mode": guidance.get("mode"), "retrieval_reason": guidance.get("reason"),
            })
        if reservation:
            used = metadata.get("tokens_used")
            if error == "provider_not_configured":
                incident.usage["tokens"] -= reservation
            elif type(used) is int and metadata.get("usage_status", "measured") == "measured" and (used > 0 or not error):
                incident.usage["tokens"] += used - reservation
            incident.usage["seconds"] += round(time.monotonic() - started, 3) - ATTEMPT_SECONDS
            incident.save(update_fields=["usage"])
        if not current_lease:
            _record(incident, "reasoning_result_discarded", claim.task, {
                "job": job.pk, "attempt": claim.attempts, "provider": metadata, "reason": "lease-or-review-changed"
            })
            return True
        if error == "automation-paused" or stopped or changed:
            _defer_for_operator(job, incident, attempted=error != "automation-paused")
            return True
        audit = {"job": job.pk, "task": job.task, "attempt": job.attempts, "input_revision": job.input_revision}
        if job.input_revision != incident.finding_revision:
            job.status = "superseded"
        elif revoked or error == "guidance-revoked":
            job.status = "queued"
            job.available_at = timezone.now()
            job.error_code = "guidance-revoked"
            audit["reason"] = "guidance-revoked"
        elif error:
            job.error_code = error
            now = timezone.now()
            delay = None if job.task == FALLBACK_TASK else _retry_delay(job, metadata, retryable, now)
            if delay is not None:
                job.status = "queued"
                job.available_at = now + timedelta(seconds=delay)
                audit["retry_at"] = job.available_at.isoformat()
            elif routed and claim.task == "investigator" and error in RECOVERABLE_OUTPUT:
                job.status = "failed"
                _schedule_fallback(incident, job, error, {})
            else:
                job.status = "failed"
                unresolved_fallback = claim.task == FALLBACK_TASK and (
                    error in RECOVERABLE_OUTPUT or error == "sol-attempt-spent"
                )
                change_phase(incident, "NEEDS_REVIEW" if unresolved_fallback else "DEGRADED", reason=error)
                if incident.packet.get("mode") != "rules":
                    audit["fallback"] = _manual_review(incident, job, error)
                if retryable:
                    audit["retry_stop"] = ("sol-attempt-spent" if job.task == FALLBACK_TASK else
                                           "attempt-limit" if job.attempts >= MAX_ATTEMPTS else "retry-window-exhausted")
            audit["error_code"] = error
            audit["provider"] = metadata
        else:
            job.status = "finished"
            job.error_code = ""
            audit["result"] = result
            if job.task in ("investigator", FALLBACK_TASK):
                if routed and job.task == "investigator" and result["status"] == "needs_evidence":
                    _schedule_fallback(incident, job, "needs_evidence", result)
                else:
                    incident.finding_revision += 1
                    incident.finding = result
                    change_phase(incident, FINDING_STATES[result["status"]], reason=result["status"])
                    if routed and result["status"] == "finding":
                        _admit(incident, "investigator", stage, job=job)
                if "review_advice" in incident.usage:
                    audit["review_advice"] = incident.usage["review_advice"]
            elif result["status"] == "proposal":
                incident.proposal = {
                    **result, "finding_revision": incident.finding_revision, "review": incident.review,
                    "evidence_digest": incident.evidence_digest,
                }
                if incident.packet.get("mode") != "rules":
                    incident.proposal["admission"] = incident.usage.get("admission")
                change_phase(incident, "PROPOSED")
            else:
                change_phase(incident, "NEEDS_REVIEW", reason=result["status"])
        job.lease_token = None
        job.lease_until = None
        job.save(update_fields=["status", "lease_token", "lease_until", "error_code", "available_at"])
        incident.save(update_fields=["finding_revision", "state", "finding", "proposal", "packet", "evidence_digest", "usage"])
        if incident.state == "NO_INCIDENT" and incident.packet.get("merchant_impact"):
            from adapters.persistence.merchant_incidents import open_merchant_investigations
            open_merchant_investigations(incident)
        _record(incident, "reasoning_" + job.status, job.task, {
            **audit, "finding_revision": incident.finding_revision, "evidence_digest": incident.evidence_digest,
        })
    return True
