"""Assess the action a diagnosis leads to: the target check, then the chain of guards.

The answer names the guard that decided and the lifecycle status that follows. It is
computed from the evidence and the moment's facts every time it is asked for; nothing
here remembers an earlier answer."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from core.attribution.engine import MechanismTable
from core.attribution.evidence import Bundle
from core.lifecycle.table import Status
from core.safety.chain import ROLLBACK_TARGET, SafetyChain, error_code
from core.safety.facts import Runtime, build_subject
from core.safety.model import HOLD, PASS, REFUSE, GuardResult, Subject
from core.safety.policy import SafetyPolicy
from core.safety.target import check_target
from core.usecases.diagnose import Diagnosis

PROCEED, NO_ACTION, NOT_APPLICABLE = "proceed", "no_action", "not_applicable"
NO_INCIDENT = ("NO_FAILURE", "WITHIN_OBJECTIVE")


@dataclass(frozen=True)
class Assessment:
    applicable: bool                       # there is an incident to act on
    subject: Optional[Subject]             # the action considered, when there is one
    offered: bool                          # the action may be shown as an option
    chain_run: bool
    target_check: Optional[GuardResult]
    results: Tuple[GuardResult, ...]       # one per guard, in the policy's order
    deciding_guard: Optional[str]
    outcome: str                           # proceed | hold | refuse | no_action | not_applicable
    status: Optional[str]                  # the lifecycle status that follows
    reason: str
    error_code: Optional[str]              # what a command to execute would be answered with now
    level: str                             # the autonomy level in force
    kill_switch: Optional[bool]
    clearable_holds: Tuple[GuardResult, ...] = ()   # holds an acknowledgement ends, cleared or not


def _level(policy: SafetyPolicy, runtime: Runtime) -> str:
    return policy.kill_switch_level if runtime.kill_switch else policy.level


def _no_candidate(attribution) -> str:
    cause = attribution.cause
    if cause is None:
        return f"attribution is {attribution.status}: no cause is named, so there is no change to revert"
    return f"the cause is a {cause.kind.replace('_', ' ')} ({cause.object}): there is no configuration change to revert"


def assess(
    bundle: Bundle, diagnosis: Diagnosis, policy: SafetyPolicy, table: MechanismTable, runtime: Runtime = Runtime(),
    action: Optional[str] = None,
) -> Assessment:
    attribution = diagnosis.attribution
    level = _level(policy, runtime)
    incident = bool(diagnosis.severity.incident) if diagnosis.severity is not None else attribution.status not in NO_INCIDENT
    if not incident or attribution.status in NO_INCIDENT:
        return Assessment(False, None, False, False, None, (), None, NOT_APPLICABLE, None,
                          "no incident: there is nothing to act on", None, level, runtime.kill_switch)

    subject = build_subject(bundle, attribution, policy, runtime, action)
    if subject is None:
        status = Status.ESCALATED if attribution.status == "ATTRIBUTED" else Status.NEEDS_REVIEW
        return Assessment(True, None, False, False, None, (), None, NO_ACTION, status.value,
                          _no_candidate(attribution), None, level, runtime.kill_switch)

    return assess_subject(subject, policy, table, runtime, attribution.status)


def assess_subject(subject: Subject, policy: SafetyPolicy, table: MechanismTable, runtime: Runtime,
                   attribution_status: str) -> Assessment:
    """Check an evidence-supported action under the policy and approvals in effect now."""
    level = _level(policy, runtime)
    minimums = {mechanism.id: mechanism.min_valid for mechanism in table.mechanisms}
    target = check_target(subject.changes, minimums)
    if target.outcome != PASS:
        return Assessment(True, subject, False, False, target, (), ROLLBACK_TARGET, REFUSE, Status.ESCALATED.value,
                          target.reason, error_code(ROLLBACK_TARGET), level, runtime.kill_switch)

    result = SafetyChain(policy).run(subject)
    deciding = result.deciding
    if deciding is None:
        outcome, status, reason, code = PROCEED, Status.EXECUTING, "every guard passes: the action may be executed", None
    elif deciding.outcome == HOLD:
        outcome, status, reason = HOLD, Status.AWAITING_APPROVAL, deciding.reason
        code = error_code(deciding.guard, deciding.outcome)
    else:
        outcome, status, reason = REFUSE, Status.ESCALATED, deciding.reason
        code = error_code(deciding.guard, deciding.outcome)
    if outcome != REFUSE and attribution_status != "ATTRIBUTED":
        # The action rests on a cause a human has not confirmed yet: that review comes first.
        status = Status.NEEDS_REVIEW
        reason = f"attribution is {attribution_status}: it is reviewed before the action is taken up; {reason}"
    return Assessment(True, subject, True, True, target, result.results, result.deciding_guard, outcome, status.value,
                      reason, code, level, runtime.kill_switch, result.clearable_holds)
