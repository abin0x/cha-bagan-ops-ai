"""Durable gates and worker progression for the isolated Case A recovery."""
from datetime import datetime, timedelta
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from adapters.persistence import automation, safety_gate
from adapters.persistence.handoff import (
    CONTROLLED_DATASET, HandoffError, _digest, _incident, _receipt, _record, _result, change_phase,
)
from adapters.persistence.models import ControlledRecovery
from adapters.platform_tracing import span
from adapters.remediation.local_git import LocalGitRecovery
from core.ports.remediation import PR_BINDING_FIELDS, RecoveryTargetError
from config.container import container
from core.usecases.recovery import verify_recovery


WORKER = "controlled-recovery-worker"
POLL_INTERVAL = timedelta(seconds=5)
LEASE_DURATION = timedelta(minutes=2)
GRANT_DURATION = timedelta(minutes=30)


def _target():
    root = settings.CONTROLLED_RECOVERY_ROOT
    if not root:
        raise HandoffError("recovery-disabled", 409, "The controlled recovery target is disabled.")
    return LocalGitRecovery(root)


def _require_role(role, allowed):
    if role != allowed:
        raise HandoffError("forbidden", 403, "This gate requires the platform engineer." if allowed == "platform"
                           else "This gate requires the on-call SRE.")


def _require_digest(value):
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise HandoffError("invalid-field", 422, "Submit the digest displayed for this decision.")


def _require_rationale(value):
    if not isinstance(value, str) or len(value) > 2000:
        raise HandoffError("invalid-field", 422, "Use a rationale of at most 2000 characters.")


def _binding(pr):
    return {field: pr[field] for field in PR_BINDING_FIELDS}


def _row(incident):
    try:
        return ControlledRecovery.objects.select_for_update().get(incident=incident)
    except ControlledRecovery.DoesNotExist:
        raise HandoffError("invalid-transition", 409, "Release the reviewed proposal first.") from None


def _event(receipt, incident, kind, actor, payload):
    receipt.incident = incident
    receipt.event_seq = _record(incident, kind, actor, payload)
    receipt.save(update_fields=["incident", "event_seq"])


def _set_state(incident, state, reason=""):
    if incident.state != state:
        change_phase(incident, state, reason=reason)
        incident.save(update_fields=["state"])


def release_holds(incident_id, *, services=None):
    """The holds that stand in the way of releasing this incident's proposal now, for display."""
    incident = _incident(incident_id, services)
    try:
        return safety_gate.current_holds(incident.dataset_id, incident.packet.get("cutoff"),
                                         kill_switch=automation.paused(incident), **safety_gate.incident_facts(incident))
    except HandoffError as error:
        return {"error": error.code, "message": error.message}


def _refused(incident_id, actor, role, acknowledged, refusal, kind="controlled_release_refused"):
    """A command the safety chain stopped leaves an audit event and nothing under its key."""
    with transaction.atomic():
        incident = _incident(incident_id, lock=True)
        _record(incident, kind, actor, {
            "error": refusal.code, "message": refusal.message, "role": role,
            "acknowledged_holds": acknowledged or [], **refusal.details,
        })


def release(incident_id, *, actor, role, plan_revision, plan_digest, idempotency_key, acknowledged_holds=None):
    """Authorize only opening an isolated pull request for the reviewed patch, after the
    safety chain is evaluated again at this moment."""
    _require_role(role, "platform")
    _require_digest(plan_digest)
    if type(plan_revision) is not int or plan_revision < 1:
        raise HandoffError("invalid-field", 422, "Submit the displayed proposal revision.")
    acknowledged = safety_gate.parse_acknowledged(acknowledged_holds, container().safety_policy())
    request = [plan_revision, plan_digest] + ([sorted(acknowledged)] if acknowledged else [])
    try:
        return _release(incident_id, actor, role, plan_revision, plan_digest, idempotency_key, acknowledged, request)
    except safety_gate.SafetyRefusal as refusal:
        _refused(incident_id, actor, role, acknowledged, refusal)
        raise


def _release(incident_id, actor, role, plan_revision, plan_digest, idempotency_key, acknowledged, request):
    with transaction.atomic():
        incident = _incident(incident_id, lock=True)
        receipt, created = _receipt(actor, f"release:{incident.pk}", idempotency_key, _digest(request))
        if not created:
            return _result(receipt, created)
        paused = automation.paused(incident, lock=True)
        if paused:
            raise HandoffError("automation-paused", 409, "Resume automation before releasing a new effect.")
        adapter = _target()
        if incident.dataset_id != CONTROLLED_DATASET or incident.scope != "payments-api":
            raise HandoffError("target-out-of-scope", 409, "The controlled target is scoped to corrected Case A payments.")
        if not incident.proposal or plan_revision != incident.finding_revision or plan_digest != _digest(incident.proposal):
            raise HandoffError("stale-revision", 409, "The reviewed proposal has changed. Reload the incident.")
        if incident.state != "PROPOSED" or ControlledRecovery.objects.filter(incident=incident).exists():
            raise HandoffError("invalid-transition", 409, "This proposal is already released or unavailable.")
        try:
            adapter.validate_patch(incident.proposal["patch"])
        except RecoveryTargetError as error:
            raise HandoffError(error.code, 409, str(error)) from None
        # Raises before anything is written: the receipt above is rolled back with it.
        safety = safety_gate.check_release(
            dataset_id=incident.dataset_id, cutoff=incident.packet.get("cutoff"), patch=incident.proposal["patch"],
            actor=actor, role=role, acknowledged=acknowledged, kill_switch=paused,
            **safety_gate.incident_facts(incident),
        )
        approved = {"actor": actor, "occurred_at": timezone.now().isoformat(), "role": role,
                    "cleared_holds": safety["cleared_holds"]}
        row = ControlledRecovery.objects.create(incident=incident, plan_revision=plan_revision, plan_digest=plan_digest,
                                                details={"release": approved}, next_poll_at=timezone.now())
        _set_state(incident, "PREPARING_PR")
        _event(receipt, incident, "controlled_pr_requested", actor, {
            "effect_id": str(row.effect_id), "plan_revision": plan_revision, "plan_digest": plan_digest,
            "safety": safety,
        })
        return _result(receipt, created)


MAX_EDITED_VALUE = 200


def edit_roles():
    """The roles that may edit a plan: those that may approve the action it leads to."""
    policy = container().safety_policy()
    rule = policy.action(policy.revert_action)
    return tuple(rule.approval_roles) if rule is not None else ()


def _edited_values(values):
    if not isinstance(values, dict) or not values:
        raise HandoffError("invalid-field", 422, "Name at least one field of the plan and its new value.")
    checked = {}
    for field, value in values.items():
        if not isinstance(field, str) or not field.strip():
            raise HandoffError("invalid-field", 422, "Name each field as it appears in the plan.")
        if not isinstance(value, str) or not value.strip() or len(value) > MAX_EDITED_VALUE:
            raise HandoffError("invalid-field", 422,
                               f"The new value of {field} must be text of 1 to {MAX_EDITED_VALUE} characters.")
        checked[field] = value.strip()
    return checked


def edit_plan(incident_id, *, actor, role, plan_revision, plan_digest, values, rationale, idempotency_key,
              services=None):
    """A named person changes values of the proposed plan before it is released. The edit
    is kept with the plan as a correction (who, role, when, why, before and after), the plan
    digest changes, and the release, the pull request and H2 then carry the edited values.
    The edited plan is checked by the safety chain now: a value the target check refuses,
    or any refusal, stops the edit; holds are left to the release. A service owner, when the
    policy lets owners approve, edits only the plans of the services named in `services`."""
    _require_digest(plan_digest)
    if type(plan_revision) is not int or plan_revision < 1:
        raise HandoffError("invalid-field", 422, "Submit the displayed proposal revision.")
    values = _edited_values(values)
    if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
        raise HandoffError("invalid-field", 422, "Explain the edit in a rationale of at most 2000 characters.")
    allowed = edit_roles()
    if role not in allowed:
        raise HandoffError("forbidden", 403, f"Editing a plan requires the role {' or '.join(allowed) or 'none'}.")
    request = [plan_revision, plan_digest, sorted(values.items()), rationale]
    scope = (services or ()) if role == "owner" else None
    try:
        return _edit_plan(incident_id, scope, actor, role, plan_revision, plan_digest, values, rationale,
                          idempotency_key, request)
    except safety_gate.SafetyRefusal as refusal:
        # Audited after the rollback of the edit: nothing is kept under the key.
        with transaction.atomic():
            incident = _incident(incident_id, lock=True)
            _record(incident, "plan_edit_refused", actor, {
                "error": refusal.code, "message": refusal.message, "role": role, "values": values,
                "rationale": rationale, **refusal.details,
            })
        raise


def _apply_edit(proposal, after):
    """The proposal with the edited values in its patch and in the planner's own plan."""
    patch = [{**item, "to_value": after[item["field"]]} if item.get("field") in after else dict(item)
             for item in proposal["patch"]]
    updated = {**proposal, "patch": patch}
    plan = proposal.get("plan")
    if isinstance(plan, dict):
        plan = dict(plan)
        if plan.get("field") in after:
            plan["to_value"] = after[plan["field"]]
        plan["additional_changes"] = [
            {**item, "to_value": after[item["field"]]} if isinstance(item, dict) and item.get("field") in after
            else item
            for item in plan.get("additional_changes") or ()
        ]
        updated["plan"] = plan
    return updated


def _edit_plan(incident_id, scope, actor, role, plan_revision, plan_digest, values, rationale, idempotency_key,
               request):
    with transaction.atomic():
        incident = _incident(incident_id, scope, lock=True)
        receipt, created = _receipt(actor, f"plan_edit:{incident.pk}", idempotency_key, _digest(request))
        if not created:
            return _result(receipt, created)
        proposal = incident.proposal
        if (incident.state != "PROPOSED" or not proposal or not proposal.get("patch")
                or ControlledRecovery.objects.filter(incident=incident).exists()):
            raise HandoffError("invalid-transition", 409, "Only a proposed plan that is not released can be edited.")
        previous_digest = _digest(proposal)
        if plan_revision != incident.finding_revision or plan_digest != previous_digest:
            raise HandoffError("stale-revision", 409, "The proposed plan has changed. Reload the incident.")
        current = {item.get("field"): item.get("to_value") for item in proposal["patch"] if isinstance(item, dict)}
        unknown = sorted(field for field in values if field not in current)
        if unknown:
            raise HandoffError("invalid-field", 422,
                               f"An edit changes values only: {', '.join(unknown)} is not a field of this plan.")
        before = {field: current[field] for field, value in values.items() if str(current[field]) != value}
        if not before:
            raise HandoffError("invalid-field", 422, "The edit changes no value of the plan.")
        after = {field: values[field] for field in before}
        updated = _apply_edit(proposal, after)
        # Raises before anything is written: the receipt above is rolled back with it.
        safety = safety_gate.check_edit(
            dataset_id=incident.dataset_id, cutoff=incident.packet.get("cutoff"), patch=updated["patch"],
            values={item["field"]: str(item["to_value"]) for item in updated["patch"]},
            kill_switch=automation.paused(incident, lock=True), autonomy_level=incident.autonomy_level,
        )
        if settings.CONTROLLED_RECOVERY_ROOT and incident.dataset_id == CONTROLLED_DATASET:
            try:
                _target().validate_patch(updated["patch"])
            except RecoveryTargetError as error:
                raise safety_gate.SafetyRefusal(error.code, 409, str(error), {
                    "deciding_guard": None, "reasons": [str(error)], "holds": [], "clearable_holds": [],
                }) from None
        correction = {"by": actor, "role": role, "at": timezone.now().isoformat(), "rationale": rationale,
                      "before": before, "after": after}
        updated["edits"] = [*(proposal.get("edits") or ()), {**correction, "previous_digest": previous_digest}]
        incident.proposal = updated
        incident.save(update_fields=["proposal"])
        _event(receipt, incident, "plan_edited", actor, {
            "correction": correction, "previous_digest": previous_digest, "digest": _digest(updated),
            "plan_revision": plan_revision, "safety": safety,
        })
        return _result(receipt, created)


def approve_merge(incident_id, *, actor, role, pr_id, repository, target, plan_revision, base_sha, head_sha,
                  diff_digest, rationale="", idempotency_key):
    """H2, after the safety chain is evaluated again at this moment."""
    try:
        return _approve_merge(incident_id, actor, role, pr_id, repository, target, plan_revision, base_sha,
                              head_sha, diff_digest, rationale, idempotency_key)
    except safety_gate.SafetyRefusal as refusal:
        _refused(incident_id, actor, role, None, refusal, kind="h2_merge_refused")
        raise


def _approve_merge(incident_id, actor, role, pr_id, repository, target, plan_revision, base_sha, head_sha,
                   diff_digest, rationale, idempotency_key):
    _require_role(role, "platform")
    _require_digest(diff_digest)
    _require_rationale(rationale)
    binding = {
        "pr_id": pr_id, "repository": repository, "target": target, "plan_revision": plan_revision,
        "base_sha": base_sha, "head_sha": head_sha, "diff_digest": diff_digest,
    }
    if (type(plan_revision) is not int or plan_revision < 1 or
            any(not isinstance(binding[field], str) or not 0 < len(binding[field]) <= 300
                for field in PR_BINDING_FIELDS if field != "plan_revision")):
        raise HandoffError("invalid-field", 422, "Submit the actual pull request and its displayed revisions.")
    with transaction.atomic():
        incident = _incident(incident_id, lock=True)
        receipt, created = _receipt(actor, f"h2:{incident.pk}", idempotency_key, _digest([binding, rationale]))
        if not created:
            return _result(receipt, created)
        if automation.paused(incident, lock=True):
            raise HandoffError("automation-paused", 409, "Resume automation before approving a new effect.")
        adapter = _target()
        row = _row(incident)
        if incident.state != "AWAITING_H2":
            raise HandoffError("invalid-transition", 409, "The pull request is unavailable for H2 review.")
        if plan_revision != row.plan_revision or binding != _binding(row.details["pr"]):
            raise HandoffError("stale-revision", 409, "The pull request has changed. Review the current Git diff.")
        try:
            actual = _refresh_pr(adapter, incident, row)
        except RecoveryTargetError as error:
            raise HandoffError(error.code, 409, str(error)) from None
        if binding != _binding(actual):
            raise HandoffError("stale-revision", 409, "The pull request has changed. Review the current Git diff.")
        # Raises before anything is written: the receipt above is rolled back with it.
        safety = safety_gate.check_merge(
            dataset_id=incident.dataset_id, cutoff=incident.packet.get("cutoff"), patch=incident.proposal["patch"],
            actor=actor, role=role, release=row.details.get("release") or {}, kill_switch=False,
            **safety_gate.incident_facts(incident),
        )
        now = timezone.now()
        grant = {
            "id": str(uuid4()), "actor": actor, "purpose": "conditional-merge", "status": "active",
            "issued_at": now.isoformat(), "expires_at": (now + GRANT_DURATION).isoformat(),
            "rationale": rationale, "pr": binding, "plan_digest": row.plan_digest,
            "automation": automation.binding(incident, lock=True),
        }
        row.details.update(grant=grant, hold_reason=None, ci=None)
        row.next_poll_at = now
        row.lease_token = row.lease_until = None
        row.save(update_fields=["details", "next_poll_at", "lease_token", "lease_until"])
        _set_state(incident, "AWAITING_CI")
        _event(receipt, incident, "h2_merge_approved", actor, {**grant, "safety": safety})
        return _result(receipt, created)


def _measure(adapter, incident, row):
    applied, samples = adapter.observe_recovery(str(incident.pk))
    if not applied or applied["revision"] != row.details["merge"]["revision"]:
        return applied, None
    verification = verify_recovery(incident.packet["impact"], incident.scope, applied, samples, timezone.now())
    verification["digest"] = _digest({
        "effect_id": str(row.effect_id), "applied": applied, "scope": incident.scope,
        "proof": verification["proof"], "budget": verification["budget"],
    }) if verification["status"] == "verified" else None
    return applied, verification


def _resolution(incident_id, actor, role, verification_digest, rationale, idempotency_key, close_incident):
    _require_role(role, "sre")
    _require_digest(verification_digest)
    _require_rationale(rationale)
    field = "closure" if close_incident else "acknowledgment"
    with transaction.atomic():
        incident = _incident(incident_id, lock=True)
        receipt, created = _receipt(actor, f"{field}:{incident.pk}", idempotency_key,
                                    _digest([verification_digest, rationale]))
        if not created:
            return _result(receipt, created)
        row = _row(incident)
        measured = row.details.get("verification") or {}
        if incident.state != "AWAITING_H3" or not measured.get("digest"):
            raise HandoffError("verification-missing", 409, "Customer recovery needs a complete, healthy hold.")
        if measured["digest"] != verification_digest:
            raise HandoffError("stale-revision", 409, "The measured verification has changed. Reload for review.")
        try:
            _, latest = _measure(_target(), incident, row)
        except RecoveryTargetError:
            raise HandoffError("verification-missing", 409, "The controller observations are unavailable.") from None
        if not latest or latest["digest"] != verification_digest:
            raise HandoffError("verification-missing", 409, "The current controller observations do not support this hold.")
        prior = row.details.get("acknowledgment")
        if close_incident and (not prior or prior["verification_digest"] != verification_digest):
            raise HandoffError("verification-missing", 409, "A named SRE must acknowledge this measured verdict first.")
        if not close_incident and prior and prior["verification_digest"] == verification_digest:
            raise HandoffError("invalid-transition", 409, "This verdict has already been acknowledged.")
        decision = {"actor": actor, "occurred_at": timezone.now().isoformat(), "rationale": rationale,
                    "verification_digest": verification_digest}
        row.details.update({field: decision, "verification": latest})
        if close_incident:
            decision["budget"] = latest["budget"]
            decision["applied_revision"] = row.details["merge"]["revision"]
            decision["hold_window"] = {
                "start": latest["proof"][0]["window_start"], "end": latest["proof"][-1]["window_end"],
            }
            _set_state(incident, "CLOSED")
            row.next_poll_at = row.lease_token = row.lease_until = None
        row.save(update_fields=["details", "next_poll_at", "lease_token", "lease_until"])
        _event(receipt, incident, "h3_closed" if close_incident else "verification_acknowledged", actor, decision)
        return _result(receipt, created)


def acknowledge(incident_id, *, actor, role, verification_digest, rationale="", idempotency_key):
    return _resolution(incident_id, actor, role, verification_digest, rationale, idempotency_key, False)


def close(incident_id, *, actor, role, verification_digest, rationale="", idempotency_key):
    return _resolution(incident_id, actor, role, verification_digest, rationale, idempotency_key, True)


def _claim(incident_id):
    now = timezone.now()
    with transaction.atomic():
        candidates = ControlledRecovery.objects.select_for_update(skip_locked=True).filter(
            Q(lease_until__isnull=True) | Q(lease_until__lte=now), next_poll_at__lte=now,
        )
        if incident_id is not None:
            candidates = candidates.filter(incident_id=incident_id)
        row = candidates.order_by("next_poll_at", "pk").first()
        if row:
            row.lease_token = uuid4()
            row.lease_until = now + LEASE_DURATION
            row.save(update_fields=["lease_token", "lease_until"])
        return row


def _valid_lease(current, claimed):
    return current.lease_token == claimed.lease_token and current.lease_until > timezone.now()


def _refresh_pr(adapter, incident, row):
    return adapter.inspect_pull_request(str(incident.pk), row.details["pr"]["pr_id"])


def _clear_grant(row, pr, reason):
    updates = {"pr": pr, "ci": None, "hold_reason": reason}
    if row.details.get("grant"):
        updates["grant"] = {**row.details["grant"], "status": "invalidated", "reason": reason}
    return "AWAITING_H2", updates, "h2_review_required"


def _merge_result(grant, merged):
    return "AWAITING_APPLY", {"merge": merged, "grant": {**grant, "status": "consumed"},
                              "hold_reason": None}, "controlled_pr_merged"


def _await_ci(adapter, incident, row):
    incident_id = str(incident.pk)
    grant = row.details["grant"]
    binding = grant["pr"]
    expires = datetime.fromisoformat(grant["expires_at"])
    merged = adapter.lookup_merge(incident_id, binding)
    if merged:
        return _merge_result(grant, merged)
    pr = _refresh_pr(adapter, incident, row)
    if _binding(pr) != binding:
        return _clear_grant(row, pr, "pull-request-changed")
    if expires <= timezone.now():
        return _clear_grant(row, pr, "approval-expired")
    ci = adapter.check_ci(incident_id, binding)
    if ci.get("status") != "passed" or any(ci.get(field) != binding[field] for field in PR_BINDING_FIELDS):
        return "AWAITING_CI", {"ci": ci, "hold_reason": "matching-ci-required"}, "controlled_ci_checked"

    # Audit and recheck dispatch eligibility before attempting the conditional Git transaction.
    with transaction.atomic():
        current_incident = _incident(incident.pk, lock=True)
        current = _row(current_incident)
        if not _valid_lease(current, row) or current_incident.state != "AWAITING_CI":
            return None
        if automation.paused(current_incident, lock=True):
            return "AWAITING_CI", {"hold_reason": "automation-paused"}, "controlled_recovery_held"
        binding_at_review = grant.get("automation", {"kill_switch_version": 0, "incident_control_version": 0})
        if automation.binding(current_incident, lock=True) != binding_at_review:
            return _clear_grant(row, pr, "automation-control-changed")
        if expires <= timezone.now():
            return _clear_grant(row, pr, "approval-expired")
        if current.details.get("ci") != ci:
            current.details["ci"] = ci
            current.save(update_fields=["details"])
            _record(current_incident, "controlled_ci_checked", WORKER, ci)
        if current.details.get("merge_admitted") != grant["id"]:
            current.details["merge_admitted"] = grant["id"]
            current.save(update_fields=["details"])
            _record(current_incident, "controlled_effect_admitted", WORKER,
                    {"effect_id": str(current.effect_id), "effect": "merge", "grant": grant["id"]})
    try:
        with span("tool.git.merge"):
            return _merge_result(grant, adapter.merge(incident_id, binding, expires_at=expires))
    except RecoveryTargetError as error:
        if error.code == "approval-expired":
            return _clear_grant(row, pr, error.code)
        raise


def _step(adapter, incident, row):
    if incident.state == "PREPARING_PR":
        with transaction.atomic():
            current_incident = _incident(incident.pk, lock=True)
            current = _row(current_incident)
            if not _valid_lease(current, row) or current_incident.state != "PREPARING_PR":
                return None
            stopped = automation.paused(current_incident, lock=True)
            if not stopped and not current.details.get("pr_admitted"):
                current.details["pr_admitted"] = True
                current.save(update_fields=["details"])
                _record(current_incident, "controlled_effect_admitted", WORKER,
                        {"effect_id": str(current.effect_id), "effect": "open-pr"})
        if stopped:
            pr = adapter.lookup_pull_request(str(incident.pk), str(row.effect_id))
            if pr is None:
                return "PREPARING_PR", {"hold_reason": "automation-paused"}, "controlled_recovery_held"
        else:
            with span("tool.git.open_pull_request"):
                pr = adapter.open_pull_request(str(incident.pk), str(row.effect_id), row.plan_revision, incident.proposal["patch"])
        return "AWAITING_H2", {"pr": pr, "hold_reason": None}, "controlled_pr_opened"
    if incident.state == "AWAITING_H2":
        pr = _refresh_pr(adapter, incident, row)
        if _binding(pr) != _binding(row.details["pr"]):
            return _clear_grant(row, pr, "pull-request-changed")
        return None
    if incident.state == "AWAITING_CI":
        return _await_ci(adapter, incident, row)

    with span("stage.verify"):
        applied, verification = _measure(adapter, incident, row)
    updates = {"applied": applied, "verification": verification}
    if not verification:
        if incident.state in ("VERIFYING", "AWAITING_H3"):
            # The revision being verified is no longer the one applied. Execution is not
            # re-entered without a new approval: the recovery is held for a person.
            return "RECOVERY_HELD", {**updates, "hold_reason": "applied-revision-changed"}, "controlled_recovery_held"
        return "AWAITING_APPLY", {**updates, "hold_reason": "awaiting-applied-revision"}, "controlled_application_observed"
    state = "AWAITING_H3" if verification["digest"] else "VERIFYING"
    return state, {**updates, "hold_reason": None}, "controlled_recovery_measured"


@span("stage.remediate")
def process_one(*, adapter=None, incident_id=None):
    """Advance one due effect without holding database locks during Git/controller I/O."""
    if adapter is None:
        if not settings.CONTROLLED_RECOVERY_ROOT:
            return False
        adapter = _target()
    claim = _claim(incident_id)
    if claim is None:
        return False
    with transaction.atomic():
        incident = _incident(claim.incident_id, lock=True)
        current = _row(incident)
        if not _valid_lease(current, claim):
            return True
        claim = current
    try:
        outcome = _step(adapter, incident, claim)
    except RecoveryTargetError as exc:
        # A changed ref is safe to re-read on the next pass. Other permanent errors hold for review.
        retryable = exc.retryable or exc.code == "pull-request-changed"
        outcome = (incident.state if retryable else "RECOVERY_HELD", {"hold_reason": exc.code}, "controlled_recovery_held")

    with transaction.atomic():
        current_incident = _incident(incident.pk, lock=True)
        row = _row(current_incident)
        if current_incident.state != incident.state or not _valid_lease(row, claim):
            return True
        if outcome:
            state, updates, event = outcome
            if state != incident.state or any(row.details.get(k) != v for k, v in updates.items()):
                _set_state(current_incident, state, updates.get("hold_reason") or "")
                if updates.get("applied") and updates["applied"] != row.details.get("applied"):
                    _record(current_incident, "controlled_revision_observed", WORKER, updates["applied"])
                row.details.update(updates)
                _record(current_incident, event, WORKER, {"effect_id": str(row.effect_id), **updates})
        row.next_poll_at = None if current_incident.state == "RECOVERY_HELD" else timezone.now() + POLL_INTERVAL
        row.lease_token = row.lease_until = None
        row.save(update_fields=["details", "next_poll_at", "lease_token", "lease_until"])
    return True
