"""Shared by the lifecycle unit and replay tests: synthetic actors, times and the paths
an incident has to be able to take. Every identifier here is made up."""
from datetime import datetime, timedelta, timezone

from core.domain.events import Actor
from core.lifecycle import open_incident, transition

T0 = datetime(2026, 12, 3, 2, 5, tzinfo=timezone(timedelta(hours=6)))
INCIDENT_ID = "INC-SYNTHETIC-1"
PLATFORM = Actor("platform", "detector")
AGENT = Actor("agent", "agent-1")
HUMAN = Actor("sre_on_call", "person-1")
WHY = "synthetic reason"

TO_ATTRIBUTED = ["start_attribution", "attribute_cause"]
TO_PLANNING = TO_ATTRIBUTED + ["start_planning"]
TO_APPROVAL = TO_PLANNING + ["request_approval"]
TO_VERIFYING = TO_APPROVAL + ["approve", "complete_execution"]
TO_RESOLVED = TO_VERIFYING + ["record_recovery", "close"]
FAILED_FIX = ["start_execution", "complete_execution", "verification_failed"]

# name -> (retry bound, triggers in order, status at the end)
PATHS = {
    "held for approval": (2, TO_APPROVAL, "AWAITING_APPROVAL"),
    "escalated while attributing": (2, ["start_attribution", "escalate"], "ESCALATED"),
    "escalated after a review request": (2, ["start_attribution", "request_review", "escalate"], "ESCALATED"),
    "escalated after attribution": (2, TO_ATTRIBUTED + ["escalate"], "ESCALATED"),
    "escalated from planning": (2, TO_PLANNING + ["escalate"], "ESCALATED"),
    "escalated by an approval timeout": (2, TO_APPROVAL + ["approval_timed_out"], "ESCALATED"),
    "escalated while awaiting approval": (2, TO_APPROVAL + ["escalate"], "ESCALATED"),
    "escalated from execution": (2, TO_APPROVAL + ["approve", "escalate"], "ESCALATED"),
    "escalated from verification": (2, TO_VERIFYING + ["escalate"], "ESCALATED"),
    "approved, executed, verified, closed": (2, TO_RESOLVED, "RESOLVED"),
    "executed without an approval step": (
        2, TO_PLANNING + ["start_execution", "complete_execution", "record_recovery", "close"], "RESOLVED"),
    "no action needed": (2, TO_PLANNING + ["plan_no_action", "record_recovery", "close"], "RESOLVED"),
    "review answered, then attributed": (
        2, ["start_attribution", "request_review", "supply_review", "attribute_cause"], "ATTRIBUTED"),
    "attribution declined by a reviewer": (2, TO_ATTRIBUTED + ["request_review"], "NEEDS_REVIEW"),
    "plan rejected": (2, TO_APPROVAL + ["reject"], "NEEDS_REVIEW"),
    "first verification fails, second fix holds": (
        2, TO_PLANNING + FAILED_FIX + ["start_execution", "complete_execution", "record_recovery", "close"], "RESOLVED"),
    "verification fails past the bound": (2, TO_PLANNING + FAILED_FIX * 3, "ESCALATED"),
    "recovery seen, then lost": (2, TO_VERIFYING + ["record_recovery", "verification_failed"], "PLANNING"),
    "escalated, resumed, closed by hand": (
        2, TO_PLANNING + ["escalate", "resume", "plan_no_action", "record_recovery", "close"], "RESOLVED"),
    "planning handed back to a reviewer": (2, TO_PLANNING + ["request_review"], "NEEDS_REVIEW"),
    "a step of the execution needs its own approval": (
        2, TO_APPROVAL + ["approve", "request_approval", "approve", "complete_execution", "record_recovery", "close"],
        "RESOLVED"),
    "recovery withdrawn, seen again, closed": (
        2, TO_VERIFYING + ["record_recovery", "withdraw_recovery", "record_recovery", "close"], "RESOLVED"),
    "reopened and closed again": (
        2, TO_RESOLVED + ["reopen", "attribute_cause", "start_planning", "plan_no_action", "record_recovery", "close"],
        "RESOLVED"),
}


def opened(bound=2, incident_id=INCIDENT_ID):
    """A new incident and its opening event."""
    return open_incident(incident_id, actor=PLATFORM, at=T0, max_verification_retries=bound, reason="synthetic anomaly")


def drive(triggers, bound=2, incident_id=INCIDENT_ID):
    """Run the triggers in order. Returns the incident after each event, and the events."""
    incident, first = opened(bound, incident_id)
    snapshots, events = [incident], [first]
    for step, trigger in enumerate(triggers, start=1):
        incident, event = transition(
            incident, trigger, actor=HUMAN, at=T0 + timedelta(seconds=step), reason=WHY, payload={"step": step})
        snapshots.append(incident)
        events.append(event)
    return snapshots, events
