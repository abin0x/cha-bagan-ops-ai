"""The incident lifecycle as data: statuses, triggers and the rows that connect them.

A row reads "from this status, this trigger leads to that status". A condition names a
fact about the incident that must hold for the row to apply; an effect names what the
move records on the incident. The names are resolved in core.lifecycle.incident.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple


class Status(str, Enum):
    DETECTED = "DETECTED"
    ATTRIBUTING = "ATTRIBUTING"
    ATTRIBUTED = "ATTRIBUTED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    PLANNING = "PLANNING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    RESOLVED = "RESOLVED"
    ESCALATED = "ESCALATED"


class Trigger(str, Enum):
    START_ATTRIBUTION = "start_attribution"
    ATTRIBUTE_CAUSE = "attribute_cause"
    REQUEST_REVIEW = "request_review"
    SUPPLY_REVIEW = "supply_review"
    START_PLANNING = "start_planning"
    REQUEST_APPROVAL = "request_approval"
    START_EXECUTION = "start_execution"      # the plan needs no approval
    PLAN_NO_ACTION = "plan_no_action"        # nothing to execute: verify, then close
    APPROVE = "approve"
    REJECT = "reject"
    APPROVAL_TIMED_OUT = "approval_timed_out"
    COMPLETE_EXECUTION = "complete_execution"
    RECORD_RECOVERY = "record_recovery"
    WITHDRAW_RECOVERY = "withdraw_recovery"  # a recorded recovery no longer holds; keep verifying
    VERIFICATION_FAILED = "verification_failed"
    REINVESTIGATE = "reinvestigate"
    CLOSE = "close"
    ESCALATE = "escalate"
    RESUME = "resume"
    REOPEN = "reopen"


@dataclass(frozen=True)
class Transition:
    source: Status
    trigger: Trigger
    target: Status
    condition: Optional[str] = None
    effect: Optional[str] = None
    needs_reason: bool = False


S, T = Status, Trigger

TRANSITIONS: Tuple[Transition, ...] = (
    Transition(S.DETECTED, T.START_ATTRIBUTION, S.ATTRIBUTING),

    Transition(S.ATTRIBUTING, T.ATTRIBUTE_CAUSE, S.ATTRIBUTED, effect="cause_attributed"),
    Transition(S.ATTRIBUTING, T.REQUEST_REVIEW, S.NEEDS_REVIEW, effect="cause_unattributed"),
    Transition(S.ATTRIBUTING, T.ESCALATE, S.ESCALATED, needs_reason=True),

    Transition(S.ATTRIBUTED, T.START_PLANNING, S.PLANNING),
    Transition(S.ATTRIBUTED, T.REQUEST_REVIEW, S.NEEDS_REVIEW, effect="cause_unattributed"),
    Transition(S.ATTRIBUTED, T.ESCALATE, S.ESCALATED, needs_reason=True),

    Transition(S.NEEDS_REVIEW, T.SUPPLY_REVIEW, S.ATTRIBUTING),
    Transition(S.NEEDS_REVIEW, T.ESCALATE, S.ESCALATED, needs_reason=True),

    Transition(S.PLANNING, T.REQUEST_APPROVAL, S.AWAITING_APPROVAL),
    Transition(S.PLANNING, T.START_EXECUTION, S.EXECUTING),
    Transition(S.PLANNING, T.PLAN_NO_ACTION, S.VERIFYING),
    Transition(S.PLANNING, T.REQUEST_REVIEW, S.NEEDS_REVIEW),   # planning ended without a plan
    Transition(S.PLANNING, T.ESCALATE, S.ESCALATED, needs_reason=True),

    Transition(S.AWAITING_APPROVAL, T.APPROVE, S.EXECUTING),
    Transition(S.AWAITING_APPROVAL, T.REJECT, S.NEEDS_REVIEW),
    Transition(S.AWAITING_APPROVAL, T.APPROVAL_TIMED_OUT, S.ESCALATED, needs_reason=True),
    Transition(S.AWAITING_APPROVAL, T.ESCALATE, S.ESCALATED, needs_reason=True),

    Transition(S.EXECUTING, T.COMPLETE_EXECUTION, S.VERIFYING),
    Transition(S.EXECUTING, T.REQUEST_APPROVAL, S.AWAITING_APPROVAL),   # a step needs its own approval
    Transition(S.EXECUTING, T.ESCALATE, S.ESCALATED, needs_reason=True),

    Transition(S.VERIFYING, T.RECORD_RECOVERY, S.VERIFYING, effect="recovery_recorded"),
    Transition(S.VERIFYING, T.WITHDRAW_RECOVERY, S.VERIFYING, effect="recovery_withdrawn"),
    Transition(S.VERIFYING, T.VERIFICATION_FAILED, S.PLANNING,
               condition="retries_left", effect="verification_failed", needs_reason=True),
    Transition(S.VERIFYING, T.VERIFICATION_FAILED, S.ESCALATED,
               condition="retries_exhausted", effect="verification_failed", needs_reason=True),
    Transition(S.VERIFYING, T.REINVESTIGATE, S.ATTRIBUTING,
               condition="retries_left", effect="verification_failed", needs_reason=True),
    Transition(S.VERIFYING, T.CLOSE, S.RESOLVED, condition="recovery_verified", effect="closed"),
    Transition(S.VERIFYING, T.ESCALATE, S.ESCALATED, effect="verification_abandoned", needs_reason=True),

    Transition(S.RESOLVED, T.REOPEN, S.ATTRIBUTING, effect="reopened", needs_reason=True),

    Transition(S.ESCALATED, T.RESUME, S.PLANNING),
)
