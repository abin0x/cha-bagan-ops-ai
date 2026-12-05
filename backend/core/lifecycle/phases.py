"""The running incident flow, read on the lifecycle table.

The flow that the API and the worker run keeps finer states than the ten statuses: a
pull request being prepared, a merge waiting for its checks. Each such state is a
*phase* of exactly one status, and each move between phases is declared here with the
triggers it stands for. `decide` resolves a move against the table every time it is
asked, so a move the table has no row for is refused, and so is a move nobody declared.

One phase has no status. An investigation that found nothing to attribute is not an
incident, and none of the ten statuses says so; it is listed as outside the lifecycle
rather than given a status it has not earned.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from core.domain.events import Actor, IncidentOpened, IncidentTransitioned, StoredEvent
from core.lifecycle.incident import CONDITIONS, WRONG_STATUS, Incident, LifecycleEvent, rebuild
from core.lifecycle.table import TRANSITIONS, Status, Transition, Trigger

S, T = Status, Trigger

# Running state -> the status it is a phase of. None: outside the lifecycle.
PHASES: Mapping[str, Optional[Status]] = {
    "INVESTIGATING": S.ATTRIBUTING,        # the investigator is reading the evidence
    "AWAITING_REVIEW": S.ATTRIBUTED,       # a cause is named; a reviewer has not confirmed it
    "REVIEWED": S.ATTRIBUTED,              # confirmed by a reviewer in a run that does not plan
    "NEEDS_REVIEW": S.NEEDS_REVIEW,
    "DEGRADED": S.NEEDS_REVIEW,            # reasoning failed; the evidence waits for a person
    "PLANNING": S.PLANNING,
    "PROPOSED": S.AWAITING_APPROVAL,       # a plan waits for its release
    "AWAITING_H2": S.AWAITING_APPROVAL,    # an open pull request waits for approval to merge
    "PREPARING_PR": S.EXECUTING,
    "AWAITING_CI": S.EXECUTING,
    "AWAITING_APPLY": S.EXECUTING,
    "VERIFYING": S.VERIFYING,
    "AWAITING_H3": S.VERIFYING,            # a verified recovery waits for a named closure
    "CLOSED": S.RESOLVED,
    "RECOVERY_HELD": S.ESCALATED,          # the recovery stopped on an error only a person can clear
    "NO_INCIDENT": None,
}
OUTSIDE = frozenset(phase for phase, status in PHASES.items() if status is None)

# The table conditions a phase vouches for by being what it is.
HOLDS: Mapping[str, Tuple[str, ...]] = {"AWAITING_H3": ("recovery_verified",)}

# The controlled recovery has one distinct follow-up action after the initial fix.
VERIFICATION_RETRIES = 1

_REVIEW_SUPPLIED = (T.SUPPLY_REVIEW, T.ATTRIBUTE_CAUSE)
_HELD_FROM = ("PREPARING_PR", "AWAITING_H2", "AWAITING_CI", "AWAITING_APPLY", "VERIFYING", "AWAITING_H3")

# (phase before, phase after) -> the triggers the move stands for, in order. A source of
# None opens the incident. No trigger: the phase changes and the status does not.
MOVES: Dict[Tuple[Optional[str], str], Tuple[Trigger, ...]] = {
    (None, "INVESTIGATING"): (T.START_ATTRIBUTION,),

    # the investigator answers
    ("INVESTIGATING", "AWAITING_REVIEW"): (T.ATTRIBUTE_CAUSE,),
    ("INVESTIGATING", "NEEDS_REVIEW"): (T.REQUEST_REVIEW,),
    ("INVESTIGATING", "DEGRADED"): (T.REQUEST_REVIEW,),
    ("INVESTIGATING", "NO_INCIDENT"): (),

    # a named reviewer confirms, replaces or declines the finding
    ("AWAITING_REVIEW", "PLANNING"): (T.START_PLANNING,),
    ("AWAITING_REVIEW", "REVIEWED"): (),
    ("AWAITING_REVIEW", "NEEDS_REVIEW"): (T.REQUEST_REVIEW,),
    ("REVIEWED", "PLANNING"): (T.START_PLANNING,),   # a finding that rested unplanned is corrected in a rules run
    ("REVIEWED", "NEEDS_REVIEW"): (T.REQUEST_REVIEW,),
    ("NEEDS_REVIEW", "REVIEWED"): _REVIEW_SUPPLIED,
    ("NEEDS_REVIEW", "PLANNING"): _REVIEW_SUPPLIED + (T.START_PLANNING,),
    ("DEGRADED", "REVIEWED"): _REVIEW_SUPPLIED,
    ("DEGRADED", "NEEDS_REVIEW"): (),
    ("PLANNING", "NEEDS_REVIEW"): (T.REQUEST_REVIEW,),
    ("PROPOSED", "NEEDS_REVIEW"): (T.REJECT,),
    ("PROPOSED", "PLANNING"): (T.REJECT,) + _REVIEW_SUPPLIED + (T.START_PLANNING,),

    # the planner answers
    ("PLANNING", "PROPOSED"): (T.REQUEST_APPROVAL,),
    ("PLANNING", "DEGRADED"): (T.REQUEST_REVIEW,),

    # release, pull request, merge, application, verification, closure
    ("PROPOSED", "PREPARING_PR"): (T.APPROVE,),
    ("PREPARING_PR", "AWAITING_H2"): (T.REQUEST_APPROVAL,),
    ("AWAITING_H2", "AWAITING_CI"): (T.APPROVE,),
    ("AWAITING_CI", "AWAITING_H2"): (T.REQUEST_APPROVAL,),
    ("AWAITING_CI", "AWAITING_APPLY"): (),
    ("AWAITING_APPLY", "VERIFYING"): (T.COMPLETE_EXECUTION,),
    ("AWAITING_APPLY", "AWAITING_H3"): (T.COMPLETE_EXECUTION, T.RECORD_RECOVERY),
    ("VERIFYING", "AWAITING_H3"): (T.RECORD_RECOVERY,),
    ("AWAITING_H3", "VERIFYING"): (T.WITHDRAW_RECOVERY,),
    ("AWAITING_H3", "CLOSED"): (T.CLOSE,),

    # Re-evaluate fresh post-apply evidence before proposing the distinct follow-up action.
    ("AWAITING_APPLY", "INVESTIGATING"): (T.COMPLETE_EXECUTION, T.REINVESTIGATE),
    ("VERIFYING", "INVESTIGATING"): (T.REINVESTIGATE,),
    ("AWAITING_H3", "INVESTIGATING"): (T.REINVESTIGATE,),

    # a recovery error that only a person can clear
    **{(phase, "RECOVERY_HELD"): (T.ESCALATE,) for phase in _HELD_FROM},
}


@dataclass(frozen=True)
class PhaseMove:
    """One allowed move of the running flow and the table rows it is made of."""

    source: Optional[str]
    target: str
    status: Optional[Status]            # after the move; None when the target is outside the lifecycle
    steps: Tuple[Transition, ...]

    @property
    def opens(self) -> bool:
        return self.source is None

    @property
    def needs_reason(self) -> bool:
        return any(step.needs_reason for step in self.steps)


class PhaseMoveRefused(Exception):
    """The table does not allow this move. Nothing has changed."""

    def __init__(self, source: Optional[str], target: str, code: str, detail: str) -> None:
        self.source, self.target, self.code = source, target, code
        self.status = PHASES.get(source) if source else None
        standing = f"{source} ({self.status.value})" if self.status else (source or "a new incident")
        super().__init__(f"{target} cannot follow {standing}: {detail}")


def status_of(phase: Optional[str]) -> Optional[Status]:
    """The status a phase belongs to. None for a phase outside the lifecycle or not known here."""
    return PHASES.get(phase) if phase else None


def snapshot(phase: str) -> Dict[str, Any]:
    """What a response or an event says about where an incident stands."""
    status = status_of(phase)
    return {"status": status.value if status else None, "phase": phase}


def decide(source: Optional[str], target: str) -> PhaseMove:
    """Ask the table whether the flow may move from one phase to another."""
    if target not in PHASES or (source is not None and source not in PHASES):
        unknown = target if target not in PHASES else source
        raise PhaseMoveRefused(source, target, WRONG_STATUS, f"{unknown} is not a phase of the lifecycle")
    if (source, target) not in MOVES:
        raise PhaseMoveRefused(source, target, WRONG_STATUS, "the flow has no such move")
    status = S.DETECTED if source is None else PHASES[source]
    steps: List[Transition] = []
    for position, trigger in enumerate(MOVES[(source, target)]):
        vouched = HOLDS.get(source, ()) if position == 0 and source else ()
        if trigger is T.REINVESTIGATE and VERIFICATION_RETRIES:
            # The worker checks its persisted prior failures before making this move.
            vouched = (*vouched, "retries_left")
        rows = [row for row in TRANSITIONS if row.source is status and row.trigger is trigger]
        allowed = [row for row in rows if row.condition is None or row.condition in vouched]
        if len(allowed) != 1:
            refusals = [CONDITIONS[row.condition].refusal for row in rows if row.condition]
            code = next((refusal for refusal in refusals if refusal), WRONG_STATUS)
            standing = status.value if status else "outside the lifecycle"
            raise PhaseMoveRefused(source, target, code, f"{trigger.value} is not allowed from {standing}")
        steps.append(allowed[0])
        status = allowed[0].target
    if status is not PHASES[target] and target not in OUTSIDE:
        raise PhaseMoveRefused(source, target, WRONG_STATUS, f"its triggers end in {status.value}")
    return PhaseMove(source, target, PHASES[target], tuple(steps))


def describe(move: PhaseMove, reason: str = "") -> Dict[str, Any]:
    """A move as plain data for an event payload: one entry per table row it used."""
    record: Dict[str, Any] = {
        "from_phase": move.source, "to_phase": move.target, "reason": reason,
        "steps": [{"trigger": step.trigger.value, "from_status": step.source.value,
                   "to_status": step.target.value} for step in move.steps],
    }
    if move.opens:
        record["opened"] = True
    return record


def lifecycle_events(incident_id: str, stored: Iterable[StoredEvent]) -> Tuple[List[LifecycleEvent], Optional[str]]:
    """The lifecycle events a stream holds, in order, and the last phase it names."""
    events: List[LifecycleEvent] = []
    phase: Optional[str] = None
    for record in stored:
        block = record.payload.get("lifecycle") or {}
        phase = block.get("phase", phase)
        actor = Actor("recorded", record.actor)
        for move in block.get("moves", ()):
            if move.get("opened"):
                events.append(IncidentOpened(
                    incident_id=incident_id, sequence=len(events) + 1, status=S.DETECTED.value, actor=actor,
                    occurred_at=record.occurred_at, max_verification_retries=VERIFICATION_RETRIES,
                    reason=move.get("reason", ""),
                ))
            for step in move.get("steps", ()):
                events.append(IncidentTransitioned(
                    incident_id=incident_id, sequence=len(events) + 1, from_status=step["from_status"],
                    to_status=step["to_status"], trigger=step["trigger"], actor=actor,
                    occurred_at=record.occurred_at, reason=move.get("reason", ""),
                ))
    return events, phase


def replay(incident_id: str, stored: Iterable[StoredEvent]) -> Tuple[Incident, Optional[str]]:
    """Rebuild an incident from its stored events with the lifecycle reducer. Returns the
    incident and the last phase the stream names; raises InvalidEventStream when the
    events do not describe a possible incident."""
    events, phase = lifecycle_events(incident_id, stored)
    return rebuild(events), phase
