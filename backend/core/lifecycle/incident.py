"""An incident as a fold over its events, and the one function that decides a move.

Nothing here reads a clock or makes an identifier: the caller supplies both. A move is
decided against the table, turned into an event, and applied with the same function a
rebuild uses, so an incident built live and one rebuilt from its events are equal.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple, Union

from core.domain.events import Actor, IncidentOpened, IncidentTransitioned
from core.lifecycle.table import TRANSITIONS, Status, Transition, Trigger

WRONG_STATUS = "WRONG_STATUS"
CLOSURE_WITHOUT_VERIFICATION = "CLOSURE_WITHOUT_VERIFICATION"

LifecycleEvent = Union[IncidentOpened, IncidentTransitioned]


@dataclass(frozen=True)
class Incident:
    incident_id: str
    status: Status
    version: int                       # sequence number of the last event applied
    max_verification_retries: int      # failed verifications that may return to planning
    unattributed: bool = False         # a flag, not a status
    recoveries_verified: int = 0       # recovery records of the current verification
    failed_verifications: int = 0      # since the incident was opened or last reopened
    closures: Tuple[IncidentTransitioned, ...] = ()   # every closure, earlier ones included
    history: Tuple[LifecycleEvent, ...] = ()

    @property
    def recovery_verified(self) -> bool:
        return self.recoveries_verified > 0

    @property
    def closure(self) -> Optional[IncidentTransitioned]:
        """The closure in force: none unless the incident is resolved now."""
        return self.closures[-1] if self.status is Status.RESOLVED and self.closures else None


class TransitionRefused(Exception):
    """The move is not allowed now. `code` is the reason to act on first; `codes` has all."""

    def __init__(self, incident: Incident, trigger: Trigger, codes: Tuple[str, ...]) -> None:
        self.incident_id = incident.incident_id
        self.current_status = incident.status
        self.version = incident.version
        self.trigger = trigger
        self.codes = codes
        self.code = codes[0]
        detail = (
            "a verified recovery must be recorded before the incident can be closed"
            if self.code == CLOSURE_WITHOUT_VERIFICATION
            else f"{trigger.value} is not allowed from {incident.status.value}"
        )
        super().__init__(
            f"{trigger.value} refused for {incident.incident_id}: {detail} (current status {incident.status.value})")


class InvalidEventStream(ValueError):
    """The events do not describe a possible incident. `code` says which rule was broken."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class Condition:
    holds: Callable[[Incident], bool]
    refusal: Optional[str]   # the code when this is what stands in the way; None for a choice between rows


CONDITIONS: Dict[str, Condition] = {
    "recovery_verified": Condition(lambda i: i.recoveries_verified > 0, CLOSURE_WITHOUT_VERIFICATION),
    "retries_left": Condition(lambda i: i.failed_verifications < i.max_verification_retries, None),
    "retries_exhausted": Condition(lambda i: i.failed_verifications >= i.max_verification_retries, None),
}

# What a move records on the incident, besides its status, version and history.
EFFECTS: Dict[str, Callable[[Incident, IncidentTransitioned], Mapping[str, Any]]] = {
    "cause_attributed": lambda i, e: {"unattributed": False},
    "cause_unattributed": lambda i, e: {"unattributed": True},
    "recovery_recorded": lambda i, e: {"recoveries_verified": i.recoveries_verified + 1},
    "recovery_withdrawn": lambda i, e: {"recoveries_verified": 0},
    "verification_failed": lambda i, e: {
        "recoveries_verified": 0, "failed_verifications": i.failed_verifications + 1},
    "verification_abandoned": lambda i, e: {"recoveries_verified": 0},
    "closed": lambda i, e: {"closures": i.closures + (e,)},
    "reopened": lambda i, e: {"recoveries_verified": 0, "failed_verifications": 0},
}


def _decide(incident: Incident, trigger: Trigger) -> Transition:
    """The row that applies now, or a refusal naming every reason that stands in the way."""
    rows = [row for row in TRANSITIONS if row.trigger is trigger]
    here = [row for row in rows if row.source is incident.status]
    for row in here:
        if row.condition is None or CONDITIONS[row.condition].holds(incident):
            return row
    codes: List[str] = []
    for row in here or rows:
        condition = CONDITIONS[row.condition] if row.condition else None
        if condition and condition.refusal and not condition.holds(incident) and condition.refusal not in codes:
            codes.append(condition.refusal)
    if not here or not codes:
        codes.append(WRONG_STATUS)
    raise TransitionRefused(incident, trigger, tuple(codes))


def open_incident(
    incident_id: str, *, actor: Actor, at: datetime, max_verification_retries: int,
    reason: str = "", payload: Optional[Mapping[str, Any]] = None,
) -> Tuple[Incident, IncidentOpened]:
    event = IncidentOpened(
        incident_id=incident_id, sequence=1, status=Status.DETECTED.value, actor=actor, occurred_at=at,
        max_verification_retries=max_verification_retries, reason=reason, payload=dict(payload or {}),
    )
    return _opened(event), event


def transition(
    incident: Incident, trigger: Union[Trigger, str], *, actor: Actor, at: datetime,
    reason: str = "", payload: Optional[Mapping[str, Any]] = None,
) -> Tuple[Incident, IncidentTransitioned]:
    """Decide one move. Returns the incident after it and the event to store, or raises
    TransitionRefused and yields nothing."""
    try:
        wanted = Trigger(trigger)
    except ValueError:
        raise ValueError(f"unknown trigger {trigger!r}") from None
    row = _decide(incident, wanted)
    if row.needs_reason and not reason.strip():
        raise ValueError(f"{wanted.value} needs a reason")
    event = IncidentTransitioned(
        incident_id=incident.incident_id, sequence=incident.version + 1,
        from_status=row.source.value, to_status=row.target.value, trigger=row.trigger.value,
        actor=actor, occurred_at=at, reason=reason, payload=dict(payload or {}),
    )
    return apply_event(incident, event), event


def _opened(event: IncidentOpened) -> Incident:
    if event.sequence != 1:
        raise InvalidEventStream("OUT_OF_SEQUENCE", f"the opening event has sequence {event.sequence}, expected 1")
    if event.status != Status.DETECTED.value:
        raise InvalidEventStream("TRANSITION_NOT_ALLOWED", f"an incident cannot open as {event.status}")
    return Incident(
        incident_id=event.incident_id, status=Status.DETECTED, version=1,
        max_verification_retries=event.max_verification_retries, history=(event,),
    )


def apply_event(incident: Incident, event: LifecycleEvent) -> Incident:
    """The incident after one more event. Rejects an event that could not have followed."""
    if not isinstance(event, IncidentTransitioned):
        raise InvalidEventStream("NOT_A_TRANSITION", f"{type(event).__name__} cannot follow an open incident")
    if event.incident_id != incident.incident_id:
        raise InvalidEventStream(
            "OTHER_INCIDENT", f"event {event.sequence} belongs to {event.incident_id}, not {incident.incident_id}")
    if event.sequence != incident.version + 1:
        raise InvalidEventStream(
            "OUT_OF_SEQUENCE", f"expected sequence {incident.version + 1}, got {event.sequence}")
    problem = f"event {event.sequence} ({event.from_status} --{event.trigger}--> {event.to_status})"
    if event.from_status != incident.status.value:
        raise InvalidEventStream(
            "TRANSITION_NOT_ALLOWED", f"{problem} does not start from the current status {incident.status.value}")
    try:
        row = _decide(incident, Trigger(event.trigger))
    except (ValueError, TransitionRefused) as refused:
        raise InvalidEventStream("TRANSITION_NOT_ALLOWED", f"{problem}: {refused}") from None
    if row.target.value != event.to_status:
        raise InvalidEventStream(
            "TRANSITION_NOT_ALLOWED", f"{problem} should lead to {row.target.value}")
    if row.needs_reason and not event.reason.strip():
        raise InvalidEventStream("REASON_MISSING", f"{problem} carries no reason")
    changes = EFFECTS[row.effect](incident, event) if row.effect else {}
    return replace(
        incident, status=row.target, version=event.sequence, history=incident.history + (event,), **changes)


def rebuild(events: Iterable[LifecycleEvent]) -> Incident:
    """Fold an ordered event stream into the incident. The same events give the same incident."""
    stream = list(events)
    if not stream:
        raise InvalidEventStream("EMPTY", "no events")
    if not isinstance(stream[0], IncidentOpened):
        raise InvalidEventStream("NOT_OPENED", "the first event must open the incident")
    incident = _opened(stream[0])
    for event in stream[1:]:
        incident = apply_event(incident, event)
    return incident
