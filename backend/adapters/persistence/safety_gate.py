"""The safety chain at the moment of a command.

The chain is evaluated here from the incident's frozen evidence and from what is true
now (kill switch, who is asking, which holds they named, the incident's autonomy level,
the values a person set when editing the plan). Nothing is read from an earlier
evaluation. A command the chain does not let through is answered with the code
of the guard that decided and with the current holds.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from adapters import presenters
from adapters.fixtures.files import UnknownDataset
from adapters.live_telemetry import TelemetryUnavailable
from adapters.persistence.handoff import HandoffError
from config.container import container
from core.decision.time_base import DecisionRefused
from core.safety.chain import ROLLBACK_TARGET
from core.safety.facts import Runtime
from core.safety.model import HOLD, REFUSE, Approval

ACKNOWLEDGED_HOLDS = "acknowledged_holds"
STALE = "stale-revision"


class SafetyRefusal(HandoffError):
    """The chain stands in the way. `details` goes into the response beside the code."""

    def __init__(self, code, status, message, details):
        super().__init__(code, status, message)
        self.details = details


def _cleared_by(policy) -> Dict[str, Sequence[str]]:
    """The roles whose acknowledgement ends each hold a human may clear."""
    return {
        "human_recency": policy.recency_cleared_by,
        "emergency": policy.emergency_cleared_by,
        "self_heal": policy.ownership_cleared_by,
    }


def parse_acknowledged(value: Any, policy) -> Optional[List[str]]:
    """None when the command names no holds; otherwise the distinct names, checked."""
    if value is None or value == "" or (isinstance(value, (list, tuple)) and not value):
        return None
    if isinstance(value, str):
        value = [value]
    known = _cleared_by(policy)
    if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) or item not in known for item in value):
        raise HandoffError("invalid-field", 422, f"{ACKNOWLEDGED_HOLDS} must list holds among: {', '.join(known)}.")
    return list(dict.fromkeys(value))


def _hold(result) -> Dict[str, Any]:
    return {
        "guard": result.guard, "outcome": result.outcome, "reason": result.reason,
        "evidence": list(result.evidence), "cleared_by": result.cleared_by, "details": dict(result.details),
    }


def edited_values(proposal: Any) -> Optional[Dict[str, str]]:
    """The values the plan now sets, by field, once a person has edited it; None while the
    plan is the one the diagnosis led to."""
    if not isinstance(proposal, dict) or not proposal.get("edits"):
        return None
    return {str(item["field"]): str(item["to_value"]) for item in proposal.get("patch") or ()
            if isinstance(item, dict) and item.get("field") is not None and item.get("to_value") is not None}


def incident_facts(incident) -> Dict[str, Any]:
    """What the incident itself adds to every evaluation of the chain: the values of an
    edited plan and the autonomy level set on the incident (None: the policy's)."""
    return {"values": edited_values(incident.proposal), "autonomy_level": getattr(incident, "autonomy_level", None)}


def _assess(dataset_id: str, cutoff: Optional[str], runtime: Runtime, values: Optional[Dict[str, str]] = None):
    box = container()
    try:
        from datetime import datetime

        as_of = datetime.fromisoformat(cutoff) if isinstance(cutoff, str) and cutoff else None
        bundle, result = box.diagnosis_snapshot(dataset_id, as_of=as_of)
    except (UnknownDataset, DecisionRefused, TelemetryUnavailable, ValueError) as exc:
        # Without the evidence the guards cannot answer: nothing is released on a guess.
        raise HandoffError("safety-evidence-unavailable", 409,
                           f"The safety chain cannot be evaluated: {type(exc).__name__}.") from None
    if not values:
        return box.safety_policy(), box.assess_safety(bundle, result, runtime)
    try:
        assessment = box.assess_safety(bundle, result, runtime, values=values)
    except ValueError:
        # An edited value on a field the supported action does not set.
        raise SafetyRefusal("plan-mismatch", 409,
                            "The plan sets fields the current diagnosis does not support.", {}) from None
    return box.safety_policy(), assessment


def current_holds(dataset_id: str, cutoff: Optional[str], kill_switch: Optional[bool], *,
                  values: Optional[Dict[str, str]] = None, autonomy_level: Optional[str] = None) -> Dict[str, Any]:
    """What stands in the way of releasing this incident's plan right now, for display.
    `clearable` are the holds the releasing person must name."""
    policy, assessment = _assess(dataset_id, cutoff, Runtime(kill_switch=kill_switch, autonomy_level=autonomy_level),
                                 values)
    roles = _cleared_by(policy)
    return {
        "clearable": [{**_hold(result), "roles": list(roles.get(result.guard, ()))} for result in assessment.clearable_holds],
        "deciding_guard": assessment.deciding_guard,
        "outcome": assessment.outcome,
        "status": assessment.status,
        "reason": assessment.reason,
        "guards": [_hold(result) for result in assessment.results],
        "rollback_target": None if assessment.target_check is None else _hold(assessment.target_check),
    }


def _patch_matches(patch: Any, subject) -> bool:
    if not isinstance(patch, list):
        return False
    proposed = sorted((str(item.get("field")), str(item.get("to_value"))) for item in patch if isinstance(item, dict))
    assessed = sorted((change.field, str(change.to_value)) for change in subject.changes)
    return len(proposed) == len(patch) and proposed == assessed


def _details(assessment) -> Dict[str, Any]:
    holds = [_hold(result) for result in assessment.results if result.outcome != "pass"]
    return {
        "deciding_guard": assessment.deciding_guard,
        "reasons": [hold["reason"] for hold in holds],
        "holds": holds,
        "clearable_holds": [result.guard for result in assessment.clearable_holds],
    }


def _stand_in_the_way(assessment, patch: Any, details: Dict[str, Any]) -> None:
    """Raise for what no acknowledgement can end: no action to take, a patch other than the
    one the diagnosis supports, or a refusal."""
    if assessment.subject is None or not assessment.chain_run:
        check = assessment.target_check
        if check is not None and check.outcome != "pass":
            details.update(deciding_guard=ROLLBACK_TARGET, holds=[_hold(check)], reasons=[check.reason])
        raise SafetyRefusal(assessment.error_code or "no-revert-candidate", 409, assessment.reason, details)
    if not _patch_matches(patch, assessment.subject):
        raise SafetyRefusal("plan-mismatch", 409,
                            "The proposal does not set the fields and values the current diagnosis supports.", details)
    if assessment.outcome == REFUSE:
        # No acknowledgement reaches a refusal: what the command named is not looked at.
        raise SafetyRefusal(assessment.error_code, 409, assessment.reason, details)


def _guards(assessment) -> List[Dict[str, Any]]:
    return [presenters._guard(result, position) for position, result in enumerate(assessment.results, 1)]


def check_merge(
    *, dataset_id: str, cutoff: Optional[str], patch: Any, actor: str, role: str, release: Dict[str, Any],
    kill_switch: Optional[bool], values: Optional[Dict[str, str]] = None, autonomy_level: Optional[str] = None,
) -> Dict[str, Any]:
    """H2: the chain is evaluated again at the moment of the merge approval. The holds the
    release acknowledged stay acknowledged, by the person and role recorded on the release;
    the merge approver satisfies guard 8. A hold that appeared since the release, a
    refusal, a sync window, the autonomy level and the kill switch stop the merge."""
    released = Approval(str(release.get("actor") or ""), str(release.get("role") or ""),
                        acknowledged=tuple(release.get("cleared_holds") or ()))
    approver = Approval(actor, role)
    _, assessment = _assess(dataset_id, cutoff, Runtime(kill_switch=kill_switch, approvals=(released, approver),
                                                        autonomy_level=autonomy_level), values)
    details = _details(assessment)
    _stand_in_the_way(assessment, patch, details)
    if assessment.outcome == HOLD:
        raise SafetyRefusal(assessment.error_code, 409, assessment.reason, details)
    return {
        "outcome": assessment.outcome,
        "decision_time": assessment.subject.decision_time.isoformat(),
        "plan_key": assessment.subject.plan_key,
        "level": assessment.level,
        "cleared_holds": [result.guard for result in assessment.results if result.acknowledged],
        "cleared_by": released.principal or None,
        "cleared_role": released.role or None,
        "approved_by": actor,
        "approved_role": role,
        "guards": _guards(assessment),
    }


def review_record(dataset_id: str, cutoff: Optional[str], kill_switch: Optional[bool], *,
                  values: Optional[Dict[str, str]] = None, autonomy_level: Optional[str] = None) -> Dict[str, Any]:
    """What the chain says, at the moment of a review, about the action the reviewed
    finding leads to. Recorded with the review; it decides nothing at that point."""
    try:
        _, assessment = _assess(dataset_id, cutoff, Runtime(kill_switch=kill_switch, autonomy_level=autonomy_level),
                                values)
    except HandoffError as error:
        return {"evaluated": False, "error": error.code, "message": error.message}
    except Exception as error:      # the review must not fail because the record cannot be made
        return {"evaluated": False, "error": "safety-not-evaluated", "message": type(error).__name__}
    return {
        "evaluated": True,
        "offered": assessment.offered,
        "chain_run": assessment.chain_run,
        "deciding_guard": assessment.deciding_guard,
        "outcome": assessment.outcome,
        "status": assessment.status,
        "error_code": assessment.error_code,
        "reason": assessment.reason,
        "clearable_holds": [result.guard for result in assessment.clearable_holds],
        "guards": _guards(assessment),
    }


def check_edit(
    *, dataset_id: str, cutoff: Optional[str], patch: Any, values: Dict[str, str], kill_switch: Optional[bool],
    autonomy_level: Optional[str] = None,
) -> Dict[str, Any]:
    """The chain's answer for an edited plan, at the moment of the edit. A value the target
    check refuses, a patch the diagnosis does not support and any refusal stop the edit;
    holds do not, because the release decides them. Returns what the edit event records."""
    _, assessment = _assess(dataset_id, cutoff, Runtime(kill_switch=kill_switch, autonomy_level=autonomy_level),
                            values)
    _stand_in_the_way(assessment, patch, _details(assessment))
    return {
        "outcome": assessment.outcome,
        "deciding_guard": assessment.deciding_guard,
        "status": assessment.status,
        "reason": assessment.reason,
        "plan_key": assessment.subject.plan_key,
        "level": assessment.level,
        "rollback_target": _hold(assessment.target_check),
        "clearable_holds": [result.guard for result in assessment.clearable_holds],
        "guards": _guards(assessment),
    }


def check_release(
    *, dataset_id: str, cutoff: Optional[str], patch: Any, actor: str, role: str, acknowledged: Any,
    kill_switch: Optional[bool], values: Optional[Dict[str, str]] = None, autonomy_level: Optional[str] = None,
) -> Dict[str, Any]:
    """Let a release through, or raise. Returns what the release event records: every
    guard's answer, and which holds were cleared, by whom and in which role."""
    box_policy = container().safety_policy()
    named = parse_acknowledged(acknowledged, box_policy)
    approval = Approval(actor, role, acknowledged=tuple(named or ()))
    policy, assessment = _assess(dataset_id, cutoff, Runtime(kill_switch=kill_switch, approvals=(approval,),
                                                             autonomy_level=autonomy_level), values)
    roles = _cleared_by(policy)
    details = _details(assessment)
    clearable = details["clearable_holds"]
    _stand_in_the_way(assessment, patch, details)

    if named is not None:
        wrong = [name for name in named if name in clearable and role not in roles[name]]
        if wrong:
            raise SafetyRefusal("forbidden", 403, f"Role {role} cannot acknowledge: {', '.join(wrong)}.", details)
        if set(named) != set(clearable):
            raise SafetyRefusal(STALE, 409, "The holds on this release have changed. Reload the incident.", details)

    if assessment.outcome == HOLD:
        raise SafetyRefusal(assessment.error_code, 409, assessment.reason, details)

    cleared = [result.guard for result in assessment.results if result.acknowledged]
    return {
        "outcome": assessment.outcome,
        "decision_time": assessment.subject.decision_time.isoformat(),
        "plan_key": assessment.subject.plan_key,
        "level": assessment.level,
        "cleared_holds": cleared,
        "cleared_by": actor if cleared else None,
        "cleared_role": role if cleared else None,
        "approved_by": actor,
        "approved_role": role,
        "guards": _guards(assessment),
    }
