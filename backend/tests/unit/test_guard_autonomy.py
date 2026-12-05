"""Guard 7: the action's level against the current autonomy level; the kill switch."""
import pytest

from core.safety.guards.autonomy import Autonomy
from core.safety.model import BY_LEVEL, HOLD, NOT_ESTABLISHED, PASS, REFUSE
from tests.safety_support import approval, shipped_policy, subject


def check(policy=None, **overrides):
    return Autonomy(policy or shipped_policy()).check(subject(**overrides))


def test_the_shipped_levels_of_the_two_actions():
    policy = shipped_policy()
    assert policy.action("open_revert_pr").level == "L1"
    assert policy.action("roll_back").level == "L2"
    assert policy.level == "L1" and policy.kill_switch_level == "L0"


def test_an_action_at_the_current_level_passes():
    result = check(action="open_revert_pr")
    assert result.outcome == PASS and result.details == {"needs": "L1", "current": "L1", "source": "policy", "kill_switch": False}


def test_an_action_above_the_current_level_is_held():
    result = check(action="roll_back")
    assert result.outcome == HOLD and result.cleared_by == BY_LEVEL
    assert result.details["needs"] == "L2" and result.details["current"] == "L1"


@pytest.mark.parametrize("level, pr, direct", [("L0", HOLD, HOLD), ("L1", PASS, HOLD), ("L2", PASS, PASS), ("L3", PASS, PASS)])
def test_every_level(level, pr, direct):
    policy = shipped_policy(autonomy={"level": level})
    assert check(policy, action="open_revert_pr").outcome == pr
    assert check(policy, action="roll_back").outcome == direct


@pytest.mark.parametrize("action", ["open_revert_pr", "roll_back"])
def test_the_kill_switch_reports_L0_and_holds_every_action(action):
    policy = shipped_policy(autonomy={"level": "L3"})
    result = check(policy, action=action, kill_switch=True)
    assert result.outcome == HOLD
    assert result.details["current"] == "L0" and result.details["kill_switch"] is True
    assert "kill switch" in result.reason


def test_no_approval_lifts_the_kill_switch():
    result = check(kill_switch=True, approvals=(approval("sre"), approval("platform")))
    assert result.outcome == HOLD


def test_a_kill_switch_whose_state_cannot_be_read_is_not_established():
    result = check(kill_switch=None)
    assert result.outcome == HOLD and NOT_ESTABLISHED in result.reason


def test_an_action_the_policy_does_not_know_is_refused():
    result = check(action="delete_namespace")
    assert result.outcome == REFUSE and "delete_namespace" in result.reason
