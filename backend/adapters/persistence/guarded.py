"""Actions on one object that the safety chain decides when they are asked for, the
incident's own autonomy level, and the approval timeout.

One action is wired: a circuit-break on one route the incident affects, through the
Remediation port. The port in use is a simulated cluster. It keeps the state of each
route and changes nothing else, and every record of it says so.

An action is held until the chain lets it through: at L2 when a named human approves
exactly that action, at L3 on its own. A level set by the on-call SRE re-evaluates the
incident's held actions at once. The kill switch puts every incident at L0 at every
evaluation, whatever level is stored. No model output reaches the level: only the
autonomy route writes it.

An approval request older than the policy's limit escalates. Nothing is approved or
executed by waiting, and an escalated action never runs.
"""
from __future__ import annotations

import hashlib
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from adapters.config.store import ConfigUnavailable
from adapters.fixtures.files import UnknownDataset
from adapters.live_telemetry import TelemetryUnavailable
from adapters.persistence import automation, safety_gate
from adapters.persistence.handoff import (
    FAULT_DATASET, HandoffError, _digest, _incident, _receipt, _record, _result, change_phase,
)
from adapters.persistence.models import EventRecord, GuardedAction, HandoffIncident
from adapters.remediation.simulated import ACTIONS
from config.container import container
from core.decision.time_base import DecisionRefused
from core.domain.actions import ActionCommand
from core.safety.facts import Runtime
from core.safety.model import PASS, REFUSE, Approval, FieldChange
from core.safety.policy import LEVELS
from core.usecases.safety import PROCEED

ACTION = "circuit_break_single_route"
REQUEST_ROLES = ("sre", "platform")
HELD, EXECUTED, ESCALATED = "held", "executed", "escalated"
# Phases in which no route action is taken: nothing is established yet, or nothing is left.
NOT_ACTIONABLE = ("INVESTIGATING", "NO_INCIDENT", "CLOSED")
WAITING_FOR_RELEASE = "PROPOSED"
TIMED_OUT = "APPROVAL_TIMED_OUT"
SWEEPER = "approval-timeout"


class _TimedOut(Exception):
    """A held request was answered after its limit. It is escalated in its own transaction."""

    def __init__(self, pk):
        super().__init__(pk)
        self.pk = pk


# --- the autonomy level ------------------------------------------------------------

def _effective(policy, incident, stopped):
    if stopped:
        return policy.kill_switch_level, "kill_switch"
    if incident.autonomy_level in LEVELS:
        return incident.autonomy_level, "incident"
    return policy.level, "policy"


def autonomy_view(incident, policy=None):
    """The level stored on the incident, the policy's level, and the one in force now."""
    stopped = automation.paused(incident)
    try:
        policy = policy or container().safety_policy()
    except ConfigUnavailable:
        return {"level": incident.autonomy_level, "default": None, "effective": None, "source": None,
                "kill_switch": stopped, "version": incident.autonomy_version, "levels": list(LEVELS),
                "error": "safety-policy-unavailable"}
    effective, source = _effective(policy, incident, stopped)
    return {"level": incident.autonomy_level, "default": policy.level, "effective": effective, "source": source,
            "kill_switch": stopped, "version": incident.autonomy_version, "levels": list(LEVELS)}


def autonomy(incident_id, *, services=None):
    return autonomy_view(_incident(incident_id, services))


def change_autonomy(incident_id, *, level, version, actor, role, rationale):
    """A named SRE sets the incident's level from the displayed version. The incident's held
    route actions are evaluated again with the new level in the same transaction."""
    if role != "sre":
        raise HandoffError("forbidden", 403, "The autonomy level of an incident is set by a named SRE.")
    if not isinstance(level, str) or level not in LEVELS:
        raise HandoffError("invalid-field", 422, f"level must be one of {', '.join(LEVELS)}.")
    if type(version) is not int or version < 0:
        raise HandoffError("invalid-field", 422, "Submit the displayed autonomy version.")
    if not isinstance(rationale, str) or not 0 < len(rationale.strip()) <= 2000:
        raise HandoffError("invalid-field", 422, "Record why the level changes, in at most 2000 characters.")
    with transaction.atomic():
        incident = _incident(incident_id, lock=True)
        if incident.autonomy_version != version:
            raise HandoffError("stale-revision", 409, "The autonomy level changed. Reload its current version.")
        policy = container().safety_policy()
        before = autonomy_view(incident, policy)
        if incident.autonomy_level == level:
            return {**before, "reevaluated": []}
        incident.autonomy_level = level
        incident.autonomy_version += 1
        incident.save(update_fields=["autonomy_level", "autonomy_version"])
        after = autonomy_view(incident, policy)
        _record(incident, "autonomy_level_changed", actor, {
            "from": before["level"], "to": level, "effective_before": before["effective"],
            "effective_after": after["effective"], "role": role, "rationale": rationale.strip(),
            "version": incident.autonomy_version,
        })
        return {**after, "reevaluated": _reevaluate(incident, actor, policy)}


# --- what the chain is told --------------------------------------------------------

def _fault_replay(incident):
    return incident.dataset_id == FAULT_DATASET or incident.packet.get("mode") in ("fault", "fault_replay")


def _require_actionable(incident):
    if _fault_replay(incident):
        raise HandoffError("invalid-transition", 409, "A model fault replay takes no action on the cluster.")
    if incident.state in NOT_ACTIONABLE:
        raise HandoffError("invalid-transition", 409, f"No route action is taken while the incident is {incident.state}.")


def _evidence(incident):
    """The bundle and diagnosis at the incident's cutoff. Without them no guard can answer,
    so nothing runs on a guess."""
    cutoff = incident.packet.get("cutoff")
    try:
        as_of = datetime.fromisoformat(cutoff) if isinstance(cutoff, str) and cutoff else None
        return container().diagnosis_snapshot(incident.dataset_id, as_of=as_of)
    except (UnknownDataset, DecisionRefused, TelemetryUnavailable, ValueError) as exc:
        raise HandoffError("safety-evidence-unavailable", 409,
                           f"The safety chain cannot be evaluated: {type(exc).__name__}.") from None


def _affected(diagnosis):
    impact = diagnosis.report.impact
    return () if impact is None else impact.affected_routes


def _target(item):
    return f"route/{item.service} {item.route}"


def _route(diagnosis, displayed):
    """The affected route whose displayed target is exactly this text. Nothing else is
    taken for it: no trimming, no change of case, no nearest match."""
    for item in _affected(diagnosis):
        if _target(item) == displayed:
            return item
    raise HandoffError("unknown-route", 422, "Name one of the incident's affected routes exactly as displayed.")


def _effect_key(incident, target):
    return hashlib.sha256(f"{incident.pk}|{ACTION}|{target}".encode("utf-8")).hexdigest()[:40]


def _changes():
    field, value, _ = ACTIONS[ACTION]
    return (FieldChange(field, value),)


def _assess(evidence, incident, target, approvals, *, stopped, applied=frozenset()):
    bundle, diagnosis = evidence
    runtime = Runtime(kill_switch=stopped, approvals=tuple(approvals), applied_keys=frozenset(applied),
                      autonomy_level=incident.autonomy_level)
    return container().assess_action(bundle, diagnosis, runtime, action=ACTION, target=target, changes=_changes())


def _clearable(assessment, policy):
    """The holds a person ends by naming them. The autonomy hold at L2 is ended by an
    approval of the action, not by naming it."""
    names = safety_gate._cleared_by(policy)
    return [result.guard for result in assessment.clearable_holds if result.guard in names]


def _answer(assessment, policy):
    return {
        "plan_key": assessment.subject.plan_key if assessment.subject is not None else None,
        "outcome": assessment.outcome,
        "deciding_guard": assessment.deciding_guard,
        "error_code": assessment.error_code,
        "reason": assessment.reason,
        "level": assessment.level,
        "holds": [safety_gate._hold(result) for result in assessment.results if result.outcome != PASS],
        "clearable_holds": _clearable(assessment, policy),
    }


def _person(principal, role, acknowledged, *, approves):
    return Approval(principal, role, acknowledged=tuple(acknowledged or ()), approves=approves)


def _approvals(row):
    """The requester named holds and asked for the action; only an approver approved it."""
    people = [_person(row.requested_by, row.requested_role, row.acknowledged, approves=False)]
    if row.approved_by:
        people.append(_person(row.approved_by, row.approved_role, row.details.get("approver_acknowledged"),
                              approves=True))
    return people


def _expired(row, policy, now):
    return now - row.requested_at >= policy.approval_timeout


def _minutes(delta):
    return round(delta.total_seconds() / 60, 1)


def _outcome(result):
    return {"applied": result.applied, "replayed": result.replayed, "before": dict(result.before or {}),
            "after": dict(result.after or {}), "detail": result.detail}


# --- executing and holding ---------------------------------------------------------

def _execute(incident, row, assessment, policy, actor, trigger):
    """Through the Remediation port, under the effect key: the same key applies once."""
    result = container().remediation().execute(ActionCommand(row.action, row.target, row.effect_key,
                                                             dict(row.arguments)))
    answer = _answer(assessment, policy)
    row.status = EXECUTED
    row.details = {**row.details, **answer, "result": _outcome(result), "trigger": trigger,
                   "executed_at": timezone.now().isoformat()}
    row.save()
    return _record(incident, "route_action_executed", actor, {
        "simulated": True, "effect_key": row.effect_key, "action": row.action, "target": row.target,
        "arguments": dict(row.arguments), "preview": row.details.get("preview"), "result": row.details["result"],
        "level": assessment.level, "guards": safety_gate._guards(assessment), "plan_key": answer["plan_key"],
        "requested_by": row.requested_by, "approved_by": row.approved_by or None,
        "approved_role": row.approved_role or None, "trigger": trigger,
    })


def _hold(incident, row, assessment, policy, actor):
    answer = _answer(assessment, policy)
    row.status = HELD
    row.details = {**row.details, **answer}
    row.save()
    return _record(incident, "route_action_held", actor, {
        "simulated": True, "effect_key": row.effect_key, "action": row.action, "target": row.target,
        "arguments": dict(row.arguments), "requested_by": row.requested_by, "acknowledged": list(row.acknowledged),
        "approved_by": row.approved_by or None, "preview": row.details.get("preview"), **answer,
    })


def _escalate(incident, row, policy, now):
    row.status = ESCALATED
    row.details = {**row.details, "escalated_at": now.isoformat(), "escalation": "approval_timed_out"}
    row.save(update_fields=["status", "details"])
    return _record(incident, "approval_timed_out", SWEEPER, {
        "request": "route_action", "effect_key": row.effect_key, "action": row.action, "target": row.target,
        "requested_at": row.requested_at.isoformat(), "waited_minutes": _minutes(now - row.requested_at),
        "limit_minutes": _minutes(policy.approval_timeout), "approved": False,
    })


def _reevaluate(incident, actor, policy):
    """The incident's held actions, asked again now. One the chain lets through runs; one
    whose approval request is too old escalates instead."""
    rows = list(GuardedAction.objects.select_for_update().filter(incident=incident, status=HELD).order_by("pk"))
    if not rows:
        return []
    try:
        _require_actionable(incident)
        evidence = _evidence(incident)
    except HandoffError as error:
        return [{"effect_key": row.effect_key, "status": row.status, "error": error.code} for row in rows]
    stopped = automation.paused(incident, lock=True)
    now = timezone.now()
    answers = []
    for row in rows:
        if _expired(row, policy, now):
            _escalate(incident, row, policy, now)
        else:
            assessment = _assess(evidence, incident, row.target, _approvals(row), stopped=stopped)
            if assessment.outcome == PROCEED:
                _execute(incident, row, assessment, policy, actor, "autonomy_level_changed")
            else:
                # Still held (or now refused): the row keeps waiting and says why.
                row.details = {**row.details, **_answer(assessment, policy)}
                row.save(update_fields=["details"])
        answers.append({"effect_key": row.effect_key, "status": row.status})
    return answers


# --- the command -------------------------------------------------------------------

def _respond(receipt, created):
    """The incident as it now stands, with the event the command recorded."""
    result = _result(receipt, created)
    event = EventRecord.objects.filter(stream_id=str(receipt.incident_id), version=receipt.event_seq).first()
    if event is not None:
        result["route_action"] = {"event": event.type,
                                  **{key: value for key, value in event.payload.items() if key != "lifecycle"}}
    return result


def _refused(incident_id, actor, role, route, named, refusal):
    """A request the chain stopped leaves an audit event and nothing under its key."""
    with transaction.atomic():
        incident = _incident(incident_id, lock=True)
        _record(incident, "route_action_refused", actor, {
            "simulated": True, "action": ACTION, "route": route, "error": refusal.code, "message": refusal.message,
            "role": role, "acknowledged_holds": named or [], **refusal.details,
        })


def _expire_one(pk, now=None):
    policy = container().safety_policy()
    with transaction.atomic():
        incident_id = GuardedAction.objects.filter(pk=pk).values_list("incident_id", flat=True).first()
        if incident_id is None:
            return False
        incident = _incident(incident_id, lock=True)
        row = GuardedAction.objects.select_for_update().get(pk=pk)
        now = now or timezone.now()
        if row.status != HELD or not _expired(row, policy, now):
            return False
        _escalate(incident, row, policy, now)
        return True


def request_route_action(incident_id, *, actor, role, idempotency_key, route, dry_run, acknowledged_holds=None,
                         approve=False, plan_key=None):
    """Ask for a circuit-break on one affected route, see it as a dry run, or approve the
    held request by its plan key. The chain is evaluated at this moment every time."""
    if role not in REQUEST_ROLES:
        raise HandoffError("forbidden", 403, "A route action is requested by a named SRE or platform engineer.")
    policy = container().safety_policy()
    rule = policy.action(ACTION)
    if rule is not None and role not in rule.approval_roles:
        raise HandoffError("forbidden", 403, f"Role {role} may not request or approve {ACTION}.")
    if not isinstance(route, str) or not route or len(route) > 300:
        raise HandoffError("invalid-field", 422, "Name the affected route exactly as displayed.")
    if type(dry_run) is not bool:
        raise HandoffError("invalid-field", 422, "dry_run must be true or false.")
    if type(approve) is not bool:
        raise HandoffError("invalid-field", 422, "approve must be true or false.")
    if approve and dry_run:
        raise HandoffError("invalid-field", 422, "A dry run approves nothing.")
    if approve and (not isinstance(plan_key, str) or not plan_key or len(plan_key) > 100):
        raise HandoffError("invalid-field", 422, "An approval names the plan_key of the exact action it approves.")
    if not approve and plan_key is not None:
        raise HandoffError("invalid-field", 422, "plan_key is sent only with an approval.")
    named = safety_gate.parse_acknowledged(acknowledged_holds, policy)
    digest = _digest(["route-action", route, dry_run, sorted(named or []), approve, plan_key])
    try:
        return _request(incident_id, actor, role, idempotency_key, route, dry_run, named, approve, plan_key, policy,
                        digest)
    except safety_gate.SafetyRefusal as refusal:
        _refused(incident_id, actor, role, route, named, refusal)
        raise
    except _TimedOut as timed_out:
        _expire_one(timed_out.pk)
        raise HandoffError("approval-timed-out", 409,
                           "The approval request for this action timed out and was escalated. It never runs.") from None


def _request(incident_id, actor, role, idempotency_key, route, dry_run, named, approve, plan_key, policy, digest):
    with transaction.atomic():
        incident = _incident(incident_id, lock=True)
        receipt, created = _receipt(actor, f"route-action:{incident.pk}", idempotency_key, digest)
        if not created:
            return _respond(receipt, created)
        _require_actionable(incident)
        evidence = _evidence(incident)
        item = _route(evidence[1], route)
        target = _target(item)
        effect_key = _effect_key(incident, target)
        row = GuardedAction.objects.select_for_update().filter(effect_key=effect_key).first()
        now = timezone.now()
        if row is not None and row.status == ESCALATED:
            raise HandoffError("approval-timed-out", 409,
                               "The approval request for this action timed out and was escalated. It never runs.")
        if row is not None and row.status == HELD and _expired(row, policy, now):
            raise _TimedOut(row.pk)
        if row is not None and row.status == EXECUTED and not dry_run:
            message = "This action was already executed on this route. It is not applied again."
            raise safety_gate.SafetyRefusal("already-applied", 409, message, {
                "deciding_guard": "idempotency", "reasons": [message], "holds": [], "clearable_holds": [],
                "effect_key": effect_key,
            })

        arguments = {"route": item.route, "service": item.service}
        dry = container().remediation().execute(ActionCommand(ACTION, target, effect_key, arguments, dry_run=True))
        preview = {"before": dict(dry.before or {}), "after": dict(dry.after or {}), "detail": dry.detail}

        # Who asked, with the holds they named, and who approved this exact action.
        if row is not None and approve:
            requester = (row.requested_by, row.requested_role, list(row.acknowledged))
        else:
            requester = (actor, role, list(named or []))
        if approve:
            approver = (actor, role, list(named or []))
        elif row is not None and row.approved_by:
            approver = (row.approved_by, row.approved_role, list(row.details.get("approver_acknowledged") or []))
        else:
            approver = None
        people = [_person(*requester, approves=False)] + ([_person(*approver, approves=True)] if approver else [])
        applied = {row.details.get("plan_key")} if row is not None and row.status == EXECUTED else set()
        stopped = automation.paused(incident, lock=True)
        assessment = _assess(evidence, incident, target, people, stopped=stopped, applied=applied - {None})
        if not assessment.applicable:
            raise HandoffError("invalid-transition", 409, assessment.reason)
        answer = _answer(assessment, policy)
        if approve and plan_key != answer["plan_key"]:
            raise HandoffError("stale-revision", 409, "The action differs from the one displayed. Reload the incident.")
        details = {"deciding_guard": assessment.deciding_guard, "reasons": [hold["reason"] for hold in answer["holds"]],
                   "holds": answer["holds"], "clearable_holds": answer["clearable_holds"]}
        if named:
            roles = safety_gate._cleared_by(policy)
            wrong = [name for name in named if name in answer["clearable_holds"] and role not in roles[name]]
            if wrong:
                raise safety_gate.SafetyRefusal("forbidden", 403, f"Role {role} cannot acknowledge: {', '.join(wrong)}.",
                                                details)

        if dry_run:
            sequence = _record(incident, "route_action_dry_run", actor, {
                "simulated": True, "effect_key": effect_key, "action": ACTION, "target": target,
                "arguments": arguments, "preview": preview, "role": role, "acknowledged": list(named or []),
                "current_status": row.status if row is not None else None, **answer,
                "guards": safety_gate._guards(assessment),
            })
        elif assessment.outcome == REFUSE:
            # No acknowledgement or approval reaches a refusal; nothing is kept.
            raise safety_gate.SafetyRefusal(assessment.error_code, 409, assessment.reason, details)
        else:
            if row is None:
                row = GuardedAction(incident=incident, effect_key=effect_key, action=ACTION, target=target,
                                    arguments=arguments, requested_at=now, details={})
            row.requested_by, row.requested_role, row.acknowledged = requester[0], requester[1], requester[2]
            if approver is not None:
                row.approved_by, row.approved_role = approver[0], approver[1]
                row.details = {**row.details, "approver_acknowledged": approver[2]}
            row.details = {**row.details, "preview": preview}
            if assessment.outcome == PROCEED:
                sequence = _execute(incident, row, assessment, policy, actor, "approval" if approve else "request")
            else:
                sequence = _hold(incident, row, assessment, policy, actor)
        receipt.incident = incident
        receipt.event_seq = sequence
        receipt.save(update_fields=["incident", "event_seq"])
        return _respond(receipt, created)


# --- what the operator sees --------------------------------------------------------

def _entry(row):
    details = row.details or {}
    return {
        "effect_key": row.effect_key, "action": row.action, "target": row.target, "arguments": dict(row.arguments),
        "status": row.status, "requested_by": row.requested_by, "requested_role": row.requested_role,
        "requested_at": row.requested_at.isoformat(), "acknowledged": list(row.acknowledged),
        "approved_by": row.approved_by or None, "approved_role": row.approved_role or None,
        "plan_key": details.get("plan_key"), "deciding_guard": details.get("deciding_guard"),
        "error_code": details.get("error_code"), "reason": details.get("reason"), "holds": details.get("holds", []),
        "clearable_holds": details.get("clearable_holds", []), "preview": details.get("preview"),
        "result": details.get("result"), "escalated_at": details.get("escalated_at"), "simulated": True,
    }


def route_action_entries(incident):
    return [_entry(row) for row in GuardedAction.objects.filter(incident=incident).order_by("pk")]


def route_options(incident_id, *, services=None):
    """The affected routes a circuit-break may be asked for, with the holds a requester
    would have to name now. Evaluated for this page; the command evaluates again."""
    incident = _incident(incident_id, services)
    try:
        _require_actionable(incident)
        evidence = _evidence(incident)
        policy = container().safety_policy()
        stopped = automation.paused(incident)
        routes = []
        for item in _affected(evidence[1]):
            target = _target(item)
            assessment = _assess(evidence, incident, target, (), stopped=stopped)
            routes.append({"target": target, "service": item.service, "route": item.route, "errors": item.errors,
                           "requests": item.requests, "clearable_holds": _clearable(assessment, policy)})
    except HandoffError as error:
        return {"error": error.code, "message": error.message}
    except ConfigUnavailable as error:
        return {"error": "safety-policy-unavailable", "message": str(error)}
    return {"action": ACTION, "routes": routes, "simulated": True}


# --- the approval timeout ----------------------------------------------------------

def _waiting_since(incident_id):
    """When the plan began waiting for its release: the first event of the trailing run of
    events recorded while the incident was in that phase."""
    since = None
    rows = EventRecord.objects.filter(stream_id=str(incident_id)).order_by("-version").values_list(
        "occurred_at", "payload")
    for occurred_at, payload in rows:
        if ((payload or {}).get("lifecycle") or {}).get("phase") != WAITING_FOR_RELEASE:
            break
        since = occurred_at
    return since


def _expire_plan(incident_id, policy, now):
    since = _waiting_since(incident_id)
    if since is None or now - since < policy.approval_timeout:
        return False
    with transaction.atomic():
        incident = _incident(incident_id, lock=True)
        since = _waiting_since(incident_id) if incident.state == WAITING_FOR_RELEASE else None
        if since is None or now - since < policy.approval_timeout:
            return False
        change_phase(incident, TIMED_OUT, reason="approval-timed-out")
        incident.save(update_fields=["state"])
        _record(incident, "approval_timed_out", SWEEPER, {
            "request": "plan_release", "waiting_since": since.isoformat(), "waited_minutes": _minutes(now - since),
            "limit_minutes": _minutes(policy.approval_timeout), "approved": False,
        })
        return True


def expire_approvals(now=None):
    """Escalate every approval request older than the policy's limit: held route actions,
    and plans waiting for their release. Nothing is approved or executed here."""
    now = now or timezone.now()
    policy = container().safety_policy()
    limit = policy.approval_timeout
    actions = [pk for pk in GuardedAction.objects.filter(status=HELD, requested_at__lte=now - limit)
               .order_by("pk").values_list("pk", flat=True) if _expire_one(pk, now)]
    plans = [str(pk) for pk in HandoffIncident.objects.filter(state=WAITING_FOR_RELEASE)
             .order_by("created_at").values_list("pk", flat=True) if _expire_plan(pk, policy, now)]
    return {"route_actions": len(actions), "plans": len(plans)}
