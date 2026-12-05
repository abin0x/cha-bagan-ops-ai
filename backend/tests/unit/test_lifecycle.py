"""The incident lifecycle as a state machine: the table decides, the code only reads it."""
import ast
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from core.domain.events import Actor, IncidentOpened, IncidentTransitioned
from core.lifecycle import (
    CLOSURE_WITHOUT_VERIFICATION,
    CONDITIONS,
    EFFECTS,
    TRANSITIONS,
    WRONG_STATUS,
    Incident,
    InvalidEventStream,
    Status,
    TransitionRefused,
    Trigger,
    apply_event,
    open_incident,
    transition,
)
from tests.lifecycle_support import AGENT, HUMAN, INCIDENT_ID, PATHS, PLATFORM, T0, WHY, drive, opened

LATER = T0 + timedelta(minutes=1)
TABLE_KEYS = {(row.source, row.trigger) for row in TRANSITIONS}
OUTSIDE_THE_TABLE = [(s, t) for s in Status for t in Trigger if (s, t) not in TABLE_KEYS]
STATE_FOR = {
    None: {},
    "recovery_verified": {"recoveries_verified": 1},
    "retries_left": {"failed_verifications": 1, "max_verification_retries": 2},
    "retries_exhausted": {"failed_verifications": 2, "max_verification_retries": 2},
}


def incident_in(status, **state):
    """An incident placed directly in a status, as if nine events had brought it there."""
    fields = {"max_verification_retries": 2, **state}
    return Incident(incident_id=INCIDENT_ID, status=Status(status), version=9, **fields)


def refusal(incident, trigger, **kwargs):
    with pytest.raises(TransitionRefused) as caught:
        transition(incident, trigger, actor=HUMAN, at=LATER, reason=WHY, **kwargs)
    return caught.value


def row_id(row):
    return f"{row.source.value}--{row.trigger.value}--{row.target.value}"


# --- the table itself -------------------------------------------------------------

def test_the_statuses_are_exactly_the_ten_named():
    assert [s.value for s in Status] == [
        "DETECTED", "ATTRIBUTING", "ATTRIBUTED", "NEEDS_REVIEW", "PLANNING",
        "AWAITING_APPROVAL", "EXECUTING", "VERIFYING", "RESOLVED", "ESCALATED",
    ]


def test_the_table_names_only_known_statuses_triggers_conditions_and_effects():
    for row in TRANSITIONS:
        assert isinstance(row.source, Status) and isinstance(row.target, Status), row
        assert isinstance(row.trigger, Trigger), row
        assert row.condition is None or row.condition in CONDITIONS, row
        assert row.effect is None or row.effect in EFFECTS, row
    assert {row.trigger for row in TRANSITIONS} == set(Trigger), "a trigger no row uses could never be accepted"


def test_rows_that_share_a_status_and_trigger_are_told_apart_by_a_condition():
    seen = {}
    for row in TRANSITIONS:
        seen.setdefault((row.source, row.trigger), []).append(row)
    for rows in seen.values():
        if len(rows) > 1:
            conditions = [row.condition for row in rows]
            assert None not in conditions and len(set(conditions)) == len(conditions), rows


def test_every_status_is_reachable_from_detected():
    reached, frontier = {Status.DETECTED}, [Status.DETECTED]
    while frontier:
        here = frontier.pop()
        for row in TRANSITIONS:
            if row.source is here and row.target not in reached:
                reached.add(row.target)
                frontier.append(row.target)
    assert reached == set(Status)


def test_no_status_is_a_dead_end():
    for status in Status:
        assert [row for row in TRANSITIONS if row.source is status and row.target is not status], status


def test_resolved_is_entered_only_from_verifying_and_only_with_a_verified_recovery():
    into_resolved = [row for row in TRANSITIONS if row.target is Status.RESOLVED]
    assert [(row.source, row.trigger, row.condition) for row in into_resolved] == [
        (Status.VERIFYING, Trigger.CLOSE, "recovery_verified")]


def test_a_resolved_incident_can_only_be_reopened_and_an_escalated_one_only_resumed():
    leaving = {status: [(row.trigger, row.target) for row in TRANSITIONS if row.source is status] for status in Status}
    assert leaving[Status.RESOLVED] == [(Trigger.REOPEN, Status.ATTRIBUTING)]
    assert leaving[Status.ESCALATED] == [(Trigger.RESUME, Status.PLANNING)]


def test_escalation_is_open_to_every_working_status_but_not_to_a_bare_detection():
    can_escalate = {row.source for row in TRANSITIONS if row.trigger is Trigger.ESCALATE}
    assert can_escalate == set(Status) - {Status.DETECTED, Status.RESOLVED, Status.ESCALATED}
    assert all(row.target is Status.ESCALATED for row in TRANSITIONS if row.trigger is Trigger.ESCALATE)


def test_every_way_into_escalated_and_every_failed_verification_and_reopening_needs_a_reason():
    for row in TRANSITIONS:
        needs = (row.target is Status.ESCALATED or
                 row.trigger in (Trigger.VERIFICATION_FAILED, Trigger.REINVESTIGATE, Trigger.REOPEN))
        assert row.needs_reason is needs, row


# --- accepted transitions ---------------------------------------------------------

@pytest.mark.parametrize("row", TRANSITIONS, ids=row_id)
def test_every_row_is_accepted_from_its_source_and_yields_its_event(row):
    before = incident_in(row.source, **STATE_FOR[row.condition])
    after, event = transition(before, row.trigger, actor=AGENT, at=LATER, reason=WHY, payload={"note": "n"})
    assert event == IncidentTransitioned(
        incident_id=INCIDENT_ID, sequence=10, from_status=row.source.value, to_status=row.target.value,
        trigger=row.trigger.value, actor=AGENT, occurred_at=LATER, reason=WHY, payload={"note": "n"},
    )
    assert (after.status, after.version, after.history) == (row.target, 10, (event,))
    assert before.status is row.source and before.version == 9, "the incident given is not changed"


def test_the_event_carries_plain_strings_so_a_store_needs_no_knowledge_of_the_machine():
    _, event = transition(incident_in("DETECTED"), "start_attribution", actor=PLATFORM, at=LATER)
    assert type(event.from_status) is str and type(event.to_status) is str and type(event.trigger) is str
    assert (event.actor.kind, event.actor.id) == ("platform", "detector")


def test_opening_yields_the_first_event_and_a_detected_incident():
    incident, event = open_incident(
        INCIDENT_ID, actor=PLATFORM, at=T0, max_verification_retries=3, reason="burn above tier", payload={"k": 1})
    assert event == IncidentOpened(
        incident_id=INCIDENT_ID, sequence=1, status="DETECTED", actor=PLATFORM, occurred_at=T0,
        max_verification_retries=3, reason="burn above tier", payload={"k": 1},
    )
    assert incident == Incident(
        incident_id=INCIDENT_ID, status=Status.DETECTED, version=1, max_verification_retries=3, history=(event,))
    assert not incident.unattributed and incident.closure is None


# --- refusals ---------------------------------------------------------------------

@pytest.mark.parametrize("status,trigger", OUTSIDE_THE_TABLE, ids=lambda v: v.value)
def test_every_pair_outside_the_table_is_refused_with_the_current_status(status, trigger):
    incident = incident_in(status)
    refused = refusal(incident, trigger)
    assert refused.current_status is status
    assert WRONG_STATUS in refused.codes
    assert (refused.incident_id, refused.trigger, refused.version) == (INCIDENT_ID, trigger, 9)
    assert incident == incident_in(status), "a refusal changes nothing"


def test_the_pairs_outside_the_table_are_generated_not_listed():
    assert len(OUTSIDE_THE_TABLE) == len(Status) * len(Trigger) - len(TABLE_KEYS)
    assert len(OUTSIDE_THE_TABLE) > 100


@pytest.mark.parametrize("status", [s for s in Status if s is not Status.VERIFYING], ids=lambda s: s.value)
def test_closing_is_refused_from_every_status_but_verifying(status):
    refused = refusal(incident_in(status), "close")
    assert refused.current_status is status
    # Nothing verified and the wrong status: both reasons are reported, the actionable one first.
    assert refused.codes == (CLOSURE_WITHOUT_VERIFICATION, WRONG_STATUS)
    assert refused.code == CLOSURE_WITHOUT_VERIFICATION


def test_closing_in_verifying_without_a_recorded_recovery_is_its_own_refusal():
    refused = refusal(incident_in("VERIFYING"), "close")
    assert refused.codes == (CLOSURE_WITHOUT_VERIFICATION,)
    assert refused.current_status is Status.VERIFYING


def test_closing_twice_is_a_wrong_status_not_a_missing_verification():
    snapshots, _ = drive(PATHS["approved, executed, verified, closed"][1])
    refused = refusal(snapshots[-1], "close")
    assert refused.codes == (WRONG_STATUS,)
    assert refused.current_status is Status.RESOLVED


def test_a_recovery_recorded_before_an_escalation_does_not_let_the_incident_close_later():
    snapshots, _ = drive(["start_attribution", "attribute_cause", "start_planning", "plan_no_action",
                          "record_recovery", "escalate"])
    assert snapshots[-1].status is Status.ESCALATED and not snapshots[-1].recovery_verified
    assert refusal(snapshots[-1], "close").codes == (CLOSURE_WITHOUT_VERIFICATION, WRONG_STATUS)
    resumed, _ = transition(snapshots[-1], "resume", actor=HUMAN, at=LATER)
    verifying, _ = transition(resumed, "plan_no_action", actor=HUMAN, at=LATER)
    assert refusal(verifying, "close").codes == (CLOSURE_WITHOUT_VERIFICATION,)


@pytest.mark.parametrize("status", ["DETECTED", "ATTRIBUTING", "ATTRIBUTED", "NEEDS_REVIEW", "PLANNING",
                                    "EXECUTING", "VERIFYING", "RESOLVED", "ESCALATED"])
def test_an_approval_is_refused_unless_the_incident_is_awaiting_one(status):
    refused = refusal(incident_in(status), "approve")
    assert (refused.code, refused.current_status) == (WRONG_STATUS, Status(status))


def test_an_incident_held_for_approval_cannot_start_executing_by_another_door():
    held = incident_in("AWAITING_APPROVAL")
    for trigger in ("start_execution", "complete_execution", "plan_no_action", "record_recovery"):
        assert refusal(held, trigger).code == WRONG_STATUS
    assert transition(held, "approve", actor=HUMAN, at=LATER)[0].status is Status.EXECUTING


def test_execution_is_entered_only_from_planning_or_from_a_granted_approval():
    into_executing = {(row.source, row.trigger) for row in TRANSITIONS if row.target is Status.EXECUTING}
    assert into_executing == {
        (Status.PLANNING, Trigger.START_EXECUTION), (Status.AWAITING_APPROVAL, Trigger.APPROVE)}


@pytest.mark.parametrize("trigger", [t for t in Trigger if t is not Trigger.RESUME], ids=lambda t: t.value)
def test_nothing_but_a_resume_moves_an_escalated_incident(trigger):
    refused = refusal(incident_in("ESCALATED", recoveries_verified=1), trigger)
    assert (refused.code, refused.current_status) == (WRONG_STATUS, Status.ESCALATED)


def test_a_bare_detection_cannot_be_escalated_planned_or_closed():
    for trigger in ("escalate", "start_planning", "request_approval", "close", "resume", "reopen"):
        assert refusal(incident_in("DETECTED"), trigger).current_status is Status.DETECTED


def test_a_refusal_says_what_was_asked_and_where_the_incident_stands():
    refused = refusal(incident_in("PLANNING"), "approve")
    assert "approve" in str(refused) and "PLANNING" in str(refused)
    assert refused.code == WRONG_STATUS == "WRONG_STATUS"
    assert CLOSURE_WITHOUT_VERIFICATION == "CLOSURE_WITHOUT_VERIFICATION"


def test_an_unknown_trigger_is_a_bad_request_not_a_conflict():
    with pytest.raises(ValueError, match="unknown trigger"):
        transition(incident_in("PLANNING"), "teleport", actor=HUMAN, at=LATER)


# --- the paths the acceptance cases need ------------------------------------------

@pytest.mark.parametrize("name", PATHS)
def test_each_required_path_ends_where_it_should(name):
    bound, triggers, end = PATHS[name]
    snapshots, events = drive(triggers, bound)
    assert snapshots[-1].status is Status(end)
    assert [e.sequence for e in events] == list(range(1, len(triggers) + 2))
    assert snapshots[-1].history == tuple(events)


def test_an_incident_awaiting_approval_stays_there_until_someone_acts():
    snapshots, _ = drive(PATHS["held for approval"][1])
    held = snapshots[-1]
    assert held.status is Status.AWAITING_APPROVAL
    outcomes = {t: transition(held, t, actor=HUMAN, at=LATER, reason=WHY)[0].status for t in
                ("approve", "reject", "approval_timed_out", "escalate")}
    assert outcomes == {
        "approve": Status.EXECUTING, "reject": Status.NEEDS_REVIEW,
        "approval_timed_out": Status.ESCALATED, "escalate": Status.ESCALATED,
    }


@pytest.mark.parametrize("bound", [0, 1, 3])
def test_a_failed_verification_returns_to_planning_up_to_the_bound_and_then_escalates(bound):
    incident, _ = opened(bound)
    for trigger in ("start_attribution", "attribute_cause", "start_planning"):
        incident, _ = transition(incident, trigger, actor=AGENT, at=LATER)
    for attempt in range(1, bound + 2):
        incident, _ = transition(incident, "start_execution", actor=AGENT, at=LATER)
        incident, _ = transition(incident, "complete_execution", actor=AGENT, at=LATER)
        incident, event = transition(incident, "verification_failed", actor=PLATFORM, at=LATER, reason="still failing")
        assert incident.failed_verifications == attempt
        assert incident.status is (Status.PLANNING if attempt <= bound else Status.ESCALATED)
        assert event.reason == "still failing"
    assert incident.status is Status.ESCALATED


def test_the_retry_bound_is_given_at_opening_and_must_be_a_whole_number_from_zero():
    for bad in (-1, 1.5, "2", None, True):
        with pytest.raises(ValueError):
            open_incident(INCIDENT_ID, actor=PLATFORM, at=T0, max_verification_retries=bad)
    with pytest.raises(TypeError):
        open_incident(INCIDENT_ID, actor=PLATFORM, at=T0)


def test_a_resume_does_not_hand_back_the_retries_already_used():
    snapshots, _ = drive(PATHS["verification fails past the bound"][1] + [
        "resume", "start_execution", "complete_execution", "verification_failed"])
    assert snapshots[-4].status is Status.PLANNING and snapshots[-4].failed_verifications == 3
    assert snapshots[-1].status is Status.ESCALATED and snapshots[-1].failed_verifications == 4


def test_a_recovery_seen_and_then_lost_no_longer_counts_as_verified():
    snapshots, _ = drive(PATHS["recovery seen, then lost"][1])
    assert snapshots[-2].recovery_verified and snapshots[-2].status is Status.VERIFYING
    assert not snapshots[-1].recovery_verified and snapshots[-1].failed_verifications == 1


def test_a_withdrawn_recovery_keeps_the_status_and_cannot_be_closed():
    snapshots, _ = drive(PATHS["approved, executed, verified, closed"][1][:-1] + ["withdraw_recovery"])
    assert snapshots[-1].status is Status.VERIFYING and not snapshots[-1].recovery_verified
    assert refusal(snapshots[-1], "close").codes == (CLOSURE_WITHOUT_VERIFICATION,)


def test_an_approval_asked_for_during_execution_holds_the_incident_until_it_is_granted():
    snapshots, _ = drive(PATHS["held for approval"][1] + ["approve", "request_approval"])
    held = snapshots[-1]
    assert held.status is Status.AWAITING_APPROVAL
    assert refusal(held, "complete_execution").code == WRONG_STATUS
    assert transition(held, "approve", actor=HUMAN, at=LATER)[0].status is Status.EXECUTING


def test_planning_that_ends_without_a_plan_returns_to_a_reviewer_not_to_execution():
    leaving = {(row.trigger, row.target) for row in TRANSITIONS if row.source is Status.PLANNING}
    assert (Trigger.REQUEST_REVIEW, Status.NEEDS_REVIEW) in leaving
    snapshots, _ = drive(PATHS["planning handed back to a reviewer"][1])
    assert refusal(snapshots[-1], "start_execution").code == WRONG_STATUS


def test_recording_a_recovery_keeps_the_status_and_counts_each_record():
    snapshots, events = drive(PATHS["no action needed"][1][:4] + ["record_recovery", "record_recovery"])
    assert [s.recoveries_verified for s in snapshots[-3:]] == [0, 1, 2]
    assert (events[-1].from_status, events[-1].to_status) == ("VERIFYING", "VERIFYING")


def test_closing_keeps_the_closing_event_as_the_closure_record():
    snapshots, events = drive(PATHS["no action needed"][1])
    closed = snapshots[-1]
    assert closed.closure is events[-1] and closed.closures == (events[-1],)
    assert (closed.closure.actor, closed.closure.occurred_at, closed.closure.reason) == (HUMAN, events[-1].occurred_at, WHY)
    assert all(s.closure is None for s in snapshots[:-1])


def test_a_reopened_incident_returns_to_attributing_and_keeps_its_first_closure():
    _, triggers, _ = PATHS["reopened and closed again"]
    snapshots, events = drive(triggers)
    first_close = events[len(PATHS["approved, executed, verified, closed"][1])]
    reopened = snapshots[len(PATHS["approved, executed, verified, closed"][1]) + 1]
    assert reopened.status is Status.ATTRIBUTING
    assert reopened.closure is None and reopened.closures == (first_close,)
    assert (reopened.recoveries_verified, reopened.failed_verifications) == (0, 0)
    assert reopened.history[-1].trigger == "reopen" and reopened.history[-1].reason == WHY
    assert first_close in reopened.history
    again = snapshots[-1]
    assert again.status is Status.RESOLVED
    assert again.closures == (first_close, events[-1]) and again.closure is events[-1]
    assert again.history[:len(reopened.history)] == reopened.history, "earlier history is never rewritten"


def test_unattributed_is_a_flag_that_travels_with_any_status():
    snapshots, _ = drive(["start_attribution", "request_review", "escalate", "resume", "plan_no_action",
                          "record_recovery", "close"])
    assert [s.unattributed for s in snapshots] == [False, False, True, True, True, True, True, True]
    assert snapshots[-1].status is Status.RESOLVED
    assert "UNATTRIBUTED" not in [s.value for s in Status]
    answered, _ = drive(PATHS["review answered, then attributed"][1])
    assert [s.unattributed for s in answered] == [False, False, True, True, False]
    declined, _ = drive(PATHS["attribution declined by a reviewer"][1])
    assert declined[-1].unattributed


# --- inputs the caller must supply ------------------------------------------------

@pytest.mark.parametrize("row", [r for r in TRANSITIONS if r.needs_reason], ids=row_id)
def test_a_transition_that_needs_a_reason_is_not_accepted_without_one(row):
    before = incident_in(row.source, **STATE_FOR[row.condition])
    for empty in ("", "   "):
        with pytest.raises(ValueError, match="reason"):
            transition(before, row.trigger, actor=HUMAN, at=LATER, reason=empty)


def test_the_time_and_every_identifier_come_from_the_caller():
    incident, _ = opened()
    with pytest.raises(ValueError):
        transition(incident, "start_attribution", actor=PLATFORM, at=datetime(2026, 12, 3, 2, 5))
    with pytest.raises(ValueError):
        open_incident("", actor=PLATFORM, at=T0, max_verification_retries=1)
    with pytest.raises(ValueError):
        Actor("", "someone")
    with pytest.raises(ValueError):
        Actor("agent", "")
    with pytest.raises(ValueError):
        transition(incident, "start_attribution", actor="platform", at=LATER)


def test_the_package_reads_no_clock_and_draws_no_random_value():
    package = Path(__file__).resolve().parents[2] / "core" / "lifecycle"
    files = sorted(package.glob("*.py"))
    assert len(files) >= 2
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                names = []
            assert not {n.split(".")[0] for n in names} & {"time", "uuid", "random", "secrets", "os"}, path.name
            if isinstance(node, ast.Attribute):
                assert node.attr not in ("now", "utcnow", "today"), f"{path.name}:{node.lineno}"


# --- sequence numbers -------------------------------------------------------------

def test_sequence_numbers_start_at_one_and_have_no_gaps():
    snapshots, events = drive(PATHS["reopened and closed again"][1])
    assert [e.sequence for e in events] == list(range(1, len(events) + 1))
    assert [s.version for s in snapshots] == list(range(1, len(events) + 1))


def test_two_decisions_taken_from_the_same_version_cannot_both_be_applied():
    snapshots, _ = drive(PATHS["held for approval"][1])
    held = snapshots[-1]
    approved, approval = transition(held, "approve", actor=HUMAN, at=LATER)
    _, timeout = transition(held, "approval_timed_out", actor=PLATFORM, at=LATER, reason="no answer in time")
    assert approval.sequence == timeout.sequence == held.version + 1
    with pytest.raises(InvalidEventStream) as caught:
        apply_event(approved, timeout)
    assert caught.value.code == "OUT_OF_SEQUENCE"
    assert approved.status is Status.EXECUTING


def test_a_stale_copy_is_one_whose_version_is_behind():
    snapshots, _ = drive(PATHS["held for approval"][1])
    stale, current = snapshots[-2], snapshots[-1]
    assert stale.version < current.version
    _, late = transition(stale, "escalate", actor=HUMAN, at=LATER, reason=WHY)
    with pytest.raises(InvalidEventStream) as caught:
        apply_event(current, late)
    assert caught.value.code == "OUT_OF_SEQUENCE"


def test_an_incident_is_a_value_that_cannot_be_edited_in_place():
    incident, _ = opened()
    with pytest.raises(Exception):
        incident.status = Status.RESOLVED
    assert replace(incident, version=1) == incident
