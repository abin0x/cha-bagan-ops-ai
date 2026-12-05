"""The one function that assigns a running state: it asks the table, and a refusal changes nothing."""
import pytest

from adapters.persistence.handoff import HandoffError, change_phase
from adapters.persistence.models import HandoffIncident


def incident_in(state=""):
    return HandoffIncident(state=state)   # never saved: these tests need no database


def test_an_allowed_move_sets_the_state_and_keeps_the_move_for_the_next_event():
    incident = incident_in()
    change_phase(incident, "INVESTIGATING")
    assert incident.state == "INVESTIGATING"
    move, = incident.pending_moves
    assert move["opened"] is True and [step["trigger"] for step in move["steps"]] == ["start_attribution"]


def test_two_moves_before_one_event_are_kept_in_order():
    incident = incident_in("AWAITING_APPLY")
    change_phase(incident, "VERIFYING")
    change_phase(incident, "AWAITING_H3", reason="five healthy windows")
    assert [(move["from_phase"], move["to_phase"]) for move in incident.pending_moves] == [
        ("AWAITING_APPLY", "VERIFYING"), ("VERIFYING", "AWAITING_H3")]
    assert incident.pending_moves[-1]["reason"] == "five healthy windows"


def test_staying_in_the_same_state_is_not_a_move():
    incident = incident_in("PLANNING")
    change_phase(incident, "PLANNING")
    assert incident.state == "PLANNING" and not getattr(incident, "pending_moves", None)


@pytest.mark.parametrize("source,target", [
    ("CLOSED", "NEEDS_REVIEW"),            # a resolved incident does not go back to a reviewer
    ("NO_INCIDENT", "REVIEWED"),           # nothing was attributed, so nothing can be confirmed
    ("INVESTIGATING", "PREPARING_PR"),     # no execution without a plan and its release
    ("PROPOSED", "AWAITING_CI"),           # a merge is approved on an open pull request, not on a plan
    ("VERIFYING", "CLOSED"),               # no closure without a verified recovery
    ("VERIFYING", "AWAITING_APPLY"),       # execution is not re-entered from verification
    ("AWAITING_H3", "AWAITING_APPLY"),
    ("RECOVERY_HELD", "AWAITING_H2"),      # the flow has no way out of a held recovery
    ("AWAITING_REVIEW", "SOMETHING_NEW"),  # a state the mapping does not know
])
def test_a_move_the_table_does_not_allow_is_the_wrong_status_conflict_and_changes_nothing(source, target):
    incident = incident_in(source)
    with pytest.raises(HandoffError) as refused:
        change_phase(incident, target, reason="because")
    assert (refused.value.code, refused.value.status) == ("invalid-transition", 409)
    assert source in refused.value.message and target in refused.value.message
    assert incident.state == source and not getattr(incident, "pending_moves", None)


def test_a_withdrawn_recovery_goes_back_to_verifying_through_its_own_row():
    incident = incident_in("AWAITING_H3")
    change_phase(incident, "VERIFYING")
    assert incident.pending_moves[0]["steps"] == [
        {"trigger": "withdraw_recovery", "from_status": "VERIFYING", "to_status": "VERIFYING"}]


def test_a_hold_needs_its_reason():
    incident = incident_in("AWAITING_CI")
    with pytest.raises(ValueError, match="needs a reason"):
        change_phase(incident, "RECOVERY_HELD")
    assert incident.state == "AWAITING_CI"
    change_phase(incident, "RECOVERY_HELD", reason="git-ref-missing")
    assert incident.pending_moves[0]["reason"] == "git-ref-missing"
