"""Guard 1: a human changed the target within the window before the decision."""
from datetime import timedelta

import pytest

from core.safety.guards.human_recency import HumanRecency
from core.safety.model import BY_APPROVAL, HOLD, NOT_ESTABLISHED, PASS
from tests.safety_support import DECISION, ago, approval, bot_change, human_change, shipped_policy, subject


def check(policy=None, **overrides):
    return HumanRecency(policy or shipped_policy()).check(subject(**overrides))


@pytest.mark.parametrize("age_minutes, outcome", [(29, HOLD), (30, PASS), (31, PASS), (1, HOLD), (0, HOLD)])
def test_the_thirty_minute_line_is_tested_from_both_sides(age_minutes, outcome):
    result = check(target_changes=(human_change(at=ago(minutes=age_minutes)),))
    assert result.outcome == outcome
    assert result.evidence == ("CHG-1",)


def test_one_second_inside_the_window_holds_and_exactly_on_it_passes():
    inside = check(target_changes=(human_change(at=ago(minutes=30) + timedelta(seconds=1)),))
    on_it = check(target_changes=(human_change(at=ago(minutes=30)),))
    assert (inside.outcome, on_it.outcome) == (HOLD, PASS)


def test_the_policy_can_count_the_boundary_as_recent():
    policy = shipped_policy(human_recency={"at_exactly_window": "hold"})
    assert check(policy, target_changes=(human_change(at=ago(minutes=30)),)).outcome == HOLD
    assert check(policy, target_changes=(human_change(at=ago(minutes=30, seconds=1)),)).outcome == PASS


def test_the_window_comes_from_the_policy():
    policy = shipped_policy(human_recency={"window": "45m"})
    assert check(policy, target_changes=(human_change(at=ago(minutes=40)),)).outcome == HOLD


def test_a_hold_names_the_principal_the_age_and_the_time_basis():
    result = check(target_changes=(human_change(who="t.ahmed@example.org", at=ago(minutes=22), basis="synced_at"),))
    assert result.outcome == HOLD and result.cleared_by == BY_APPROVAL
    assert result.details["principal"] == "t.ahmed@example.org"
    assert result.details["age_minutes"] == 22
    assert result.details["age_from"] == "synced_at"
    assert "t.ahmed@example.org" in result.reason and "22 minutes" in result.reason
    assert "\n" not in result.reason


def test_a_recent_change_by_automation_does_not_hold():
    result = check(target_changes=(bot_change(at=ago(minutes=5)),))
    assert result.outcome == PASS


def test_any_recent_human_change_to_the_target_holds_not_only_the_one_being_undone():
    older = human_change("CHG-1", at=ago(minutes=120))
    other = human_change("CHG-2", who="second@example.org", at=ago(minutes=10), undone_by_action=False)
    result = check(target_changes=(older, other))
    assert result.outcome == HOLD and result.evidence == ("CHG-2",)
    assert result.details["principal"] == "second@example.org"


def test_a_human_change_with_no_time_is_not_established():
    result = check(target_changes=(human_change(at=None),))
    assert result.outcome == HOLD
    assert NOT_ESTABLISHED in result.reason and result.evidence == ("CHG-1",)


def test_no_recorded_change_to_the_target_is_not_established():
    result = check(target_changes=())
    assert result.outcome == HOLD and NOT_ESTABLISHED in result.reason


def test_an_acknowledgement_by_a_listed_role_that_names_the_hold_clears_it():
    recent = (human_change(at=ago(minutes=4)),)
    named = ("human_recency",)
    cleared = check(target_changes=recent, approvals=(approval("platform", "p.eng@example.org", names=named),))
    assert cleared.outcome == PASS and cleared.acknowledged is True
    assert "p.eng@example.org" in cleared.reason and "4 minutes" in cleared.reason
    assert cleared.details["acknowledged_by"] == "p.eng@example.org" and cleared.details["acknowledged_role"] == "platform"
    assert check(target_changes=recent, approvals=(approval("owner", names=named),)).outcome == HOLD
    assert check(target_changes=recent, approvals=(approval("sre", principal_class="bot", names=named),)).outcome == HOLD


def test_an_approval_that_does_not_name_the_hold_does_not_clear_it():
    recent = (human_change(at=ago(minutes=4)),)
    assert check(target_changes=recent, approvals=(approval("sre"),)).outcome == HOLD
    assert check(target_changes=recent, approvals=(approval("sre", names=("emergency",)),)).outcome == HOLD


def test_a_guard_that_passes_on_its_own_is_not_marked_acknowledged():
    old = (human_change(at=ago(minutes=90)),)
    result = check(target_changes=old, approvals=(approval("sre", names=("human_recency",)),))
    assert result.outcome == PASS and result.acknowledged is False


def test_the_decision_time_is_the_subjects_not_the_wall_clock():
    # The change is days old by the wall clock and four minutes old at the decision.
    result = check(decision_time=DECISION, target_changes=(human_change(at=ago(minutes=4)),))
    assert result.outcome == HOLD and result.details["age_minutes"] == 4
