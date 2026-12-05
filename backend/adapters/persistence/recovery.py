"""Durable gates and worker progression for the isolated Case A recovery."""
from datetime import datetime, timedelta
import re
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from adapters.persistence import automation, safety_gate
from adapters.persistence.handoff import (
    CONTROLLED_DATASET, HandoffError, _digest, _incident, _receipt, _record, _result, change_phase,
    reopen_investigation,
)
from adapters.persistence.models import ControlledRecovery
from adapters.platform_tracing import span
from adapters.remediation.local_git import LocalGitRecovery, RETRY_PATH
from core.lifecycle.phases import VERIFICATION_RETRIES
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


def _action_digest(scope, patch):
    # Effect identity survives reordered fields, regenerated change IDs and a different model or plan revision.
    keys = ("repository", "path", "object_kind", "target", "field", "to_value")
    return _digest([scope, sorted(tuple(item[key] for key in keys) for item in patch)])


def _verification_target(incident):
    target = incident.packet.get("verification_target") or {}
    configured = settings.CONTROLLED_VERIFICATION_MERCHANT
    merchants = target.get("merchants", [configured] if configured else [])
    if (target.get("scope", incident.scope) != incident.scope or not isinstance(merchants, list)
            or len(merchants) > 10 or any(not isinstance(name, str) or not re.fullmatch(r"[\w.-]{1,64}", name, re.ASCII)
                                          for name in merchants) or len(set(merchants)) != len(merchants)):
        raise HandoffError("invalid-cohort", 422, "Use distinct scoped merchant identifiers for this workload.")
    return {"scope": incident.scope, "merchants": sorted(merchants),
            **({"policies": target["policies"]} if target.get("policies") else {}),
            "source": target.get("source", "configured controlled workload")}


def release_holds(incident_id, *, services=None, merchants=()):
    """The holds that stand in the way of releasing this incident's proposal now, for display."""
    incident = _incident(incident_id, services, merchants=merchants)
    try:
        return safety_gate.current_holds(incident.dataset_id, incident.packet.get("cutoff"),
                                         kill_switch=automation.paused(incident), packet=incident.packet)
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
        if (incident.packet.get("mode", "hosted") != "hosted" or incident.dataset_id != CONTROLLED_DATASET
                or incident.scope != "payments-api"):
            raise HandoffError("target-out-of-scope", 409, "The controlled target is scoped to corrected Case A payments.")
        if not incident.proposal or plan_revision != incident.finding_revision or plan_digest != _digest(incident.proposal):
            raise HandoffError("stale-revision", 409, "The reviewed proposal has changed. Reload the incident.")
        previous = ControlledRecovery.objects.select_for_update().filter(incident=incident).first()
        if incident.state != "PROPOSED" or (previous and not previous.details.get("failed_recovery")):
            raise HandoffError("invalid-transition", 409, "This proposal is already released or unavailable.")
        try:
            adapter.validate_patch(incident.proposal["patch"])
        except RecoveryTargetError as error:
            raise HandoffError(error.code, 409, str(error)) from None
        action_digest = _action_digest(incident.scope, incident.proposal["patch"])
        failures = list(previous.details.get("prior_failures", [])) if previous else []
        if previous:
            failures.append(previous.details["failed_recovery"])
        if any(item["action_digest"] == action_digest for item in failures):
            raise HandoffError("ineffective-action", 409, "This action already failed to restore the same incident.")
        if incident.proposal["patch"][0]["path"] == RETRY_PATH and not failures:
            raise HandoffError("invalid-transition", 409, "The retry-policy change requires post-recovery evidence.")
        safety = safety_gate.check_release(
            dataset_id=incident.dataset_id, cutoff=incident.packet.get("cutoff"), patch=incident.proposal["patch"],
            actor=actor, role=role, acknowledged=acknowledged, kill_switch=paused, packet=incident.packet,
        )
        approved = {"actor": actor, "occurred_at": timezone.now().isoformat(), "role": role,
                    "cleared_holds": safety["cleared_holds"]}
        row = previous or ControlledRecovery(incident=incident)
        verification_target = (previous.details.get("verification_target", {"scope": incident.scope, "merchants": []})
                               if previous else _verification_target(incident))
        retry_storm = (previous.details.get("probe_retry_storm", False) if previous else
                       incident.packet.get("probe_retry_storm", settings.CONTROLLED_PROBE_RETRY_STORM))
        baseline = previous.details.get("verification_baseline", incident.packet["impact"]) if previous else incident.packet["impact"]
        row.effect_id, row.plan_revision, row.plan_digest = uuid4(), plan_revision, plan_digest
        row.details = {"release": approved, "verification_target": verification_target, "probe_retry_storm": retry_storm,
                       "verification_baseline": baseline, "action_digest": action_digest, "prior_failures": failures}
        row.next_poll_at = timezone.now()
        row.lease_token = row.lease_until = None
        row.save()
        _set_state(incident, "PREPARING_PR")
        _event(receipt, incident, "controlled_pr_requested", actor, {
            "effect_id": str(row.effect_id), "plan_revision": plan_revision, "plan_digest": plan_digest,
            "action_digest": action_digest, "verification_target": verification_target,
            "safety": safety,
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
            actor=actor, role=role, release=row.details.get("release") or {}, kill_switch=False, packet=incident.packet,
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
    target = row.details.get("verification_target", {})
    merchants, policies = target.get("merchants", []), target.get("policies", {})
    baseline = row.details.get("verification_baseline", incident.packet["impact"])
    verification = verify_recovery(baseline, incident.scope, applied, samples, timezone.now(),
                                   merchants=merchants, merchant_policies=policies)
    verification["digest"] = _digest({
        "effect_id": str(row.effect_id), "applied": applied, "scope": incident.scope,
        "proof": verification["proof"], "budget": verification["budget"], **({"merchants": merchants} if merchants else {}),
        **({"merchant_policies": policies} if policies else {}),
    }) if verification["status"] == "verified" else None
    return applied, verification


def _post_apply_packet(adapter, incident, row, applied, verification):
    """Freeze only measured post-apply facts. The original case and grant remain in immutable history."""
    sample = verification["samples"][-1]
    target = row.details.get("verification_target", {"scope": incident.scope, "merchants": []})
    failed = next(item for item in verification["scopes"] if item["status"] == "unhealthy")
    impact = {"eligible": failed["eligible"], "failed": failed["failed"], "excluded": 0, "coverage": 1.0,
              "window_start": sample["window_start"], "window_end": sample["window_end"],
              "objective": float(failed["objective"])}
    cycle = incident.packet.get("cycle", 1) + 1
    action_digest = row.details.get("action_digest") or _action_digest(incident.scope, incident.proposal["patch"])
    failure = {"effect_id": str(row.effect_id), "action_digest": action_digest, "applied_revision": applied["revision"],
               "verification_status": verification["status"], "failed_scopes": verification["failed_scopes"],
               "cutoff": sample["window_end"], "previous_evidence_digest": incident.evidence_digest}
    evidence = [{"id": "impact:post-apply", "kind": "impact", "source": "controlled-payment-probe",
                 "scope": failed["name"], **impact}]
    for index, scoped in enumerate(verification["scopes"]):
        if scoped["eligible"] is None:
            continue
        evidence.append({"id": f"metric:post-apply:{index}", "kind": "metric", "name": "eligible_payment_failures",
                         "labels": {"scope": scoped["name"], "scope_kind": scoped["kind"], "service": incident.scope},
                         "at": sample["window_end"], "value": scoped["failed"], "eligible": scoped["eligible"]})
    if sample.get("retry_attempts", 0):
        evidence.append({"id": "metric:retry-attempts", "kind": "metric", "name": "payment_retry_attempts",
                         "labels": {"service": incident.scope}, "at": sample["window_end"],
                         "value": sample["retry_attempts"]})
        change = adapter.retry_change(str(incident.pk), applied)
        if change:
            evidence.append(change)
    return {"dataset_id": incident.dataset_id, "cycle": cycle, "cutoff": sample["window_end"], "scope": incident.scope,
            "directory": incident.packet.get("directory", []), "impact": impact, "evidence": evidence,
            "verification_target": target, "failed_recovery": failure,
            "gaps": ["Only the controlled Git target and synthetic post-apply payment workload were observed."]}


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


def _rehearse(adapter, incident, row, pr):
    return adapter.rehearse(str(incident.pk), pr, merchants=row.details.get("verification_target", {}).get("merchants", ()),
                            retry_storm=row.details.get("probe_retry_storm", False))


def _clear_grant(adapter, incident, row, pr, reason):
    updates = {"pr": pr, "ci": None, "hold_reason": reason}
    if not row.details.get("rehearsal") or _binding(pr) != _binding(row.details["pr"]):
        updates["rehearsal"] = _rehearse(adapter, incident, row, pr)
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
        return _clear_grant(adapter, incident, row, pr, "pull-request-changed")
    if expires <= timezone.now():
        return _clear_grant(adapter, incident, row, pr, "approval-expired")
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
            return _clear_grant(adapter, incident, row, pr, "automation-control-changed")
        if expires <= timezone.now():
            return _clear_grant(adapter, incident, row, pr, "approval-expired")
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
            return _clear_grant(adapter, incident, row, pr, error.code)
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
        return "AWAITING_H2", {"pr": pr, "hold_reason": None, "rehearsal": _rehearse(adapter, incident, row, pr)}, "controlled_pr_opened"
    if incident.state == "AWAITING_H2":
        pr = _refresh_pr(adapter, incident, row)
        if _binding(pr) != _binding(row.details["pr"]):
            return _clear_grant(adapter, incident, row, pr, "pull-request-changed")
        if not row.details.get("rehearsal"):
            return "AWAITING_H2", {"rehearsal": _rehearse(adapter, incident, row, pr)}, "controlled_rehearsal_observed"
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
    if verification["status"] == "unhealthy" and verification["failed_scopes"]:
        packet = _post_apply_packet(adapter, incident, row, applied, verification)
        updates["failed_recovery"] = packet["failed_recovery"]
        if len(row.details.get("prior_failures", ())) >= VERIFICATION_RETRIES:
            return "RECOVERY_HELD", {**updates, "hold_reason": "verification-retries-exhausted"}, "controlled_recovery_held"
        return "INVESTIGATING", {**updates, "post_apply_packet": packet}, "controlled_recovery_failed"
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
                packet = updates.pop("post_apply_packet", None)
                if packet is None:
                    _set_state(current_incident, state, updates.get("hold_reason") or "")
                if updates.get("applied") and updates["applied"] != row.details.get("applied"):
                    _record(current_incident, "controlled_revision_observed", WORKER, updates["applied"])
                row.details.update(updates)
                _record(current_incident, event, WORKER, {"effect_id": str(row.effect_id), **updates})
                if packet:
                    failure = packet["failed_recovery"]
                    reopen_investigation(current_incident, packet, failed_effect_id=row.effect_id,
                                         blocked_action_digest=failure["action_digest"])
        row.next_poll_at = (None if row.details.get("failed_recovery") or current_incident.state == "RECOVERY_HELD"
                            else timezone.now() + POLL_INTERVAL)
        row.lease_token = row.lease_until = None
        row.save(update_fields=["details", "next_poll_at", "lease_token", "lease_until"])
    return True
