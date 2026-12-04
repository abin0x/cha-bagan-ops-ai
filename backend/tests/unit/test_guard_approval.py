"""Guard 8: a named human approval of the required role exists."""
from core.safety.guards.approval import ApprovalGuard
from core.safety.model import BY_APPROVAL, HOLD, PASS, REFUSE, Approval
from tests.safety_support import approval, raw_policy, shipped_policy, subject


def check(policy=None, **overrides):
    return ApprovalGuard(policy or shipped_policy()).check(subject(**overrides))


def test_without_an_approval_the_action_is_held():
    result = check()
    assert result.outcome == HOLD and result.cleared_by == BY_APPROVAL
    assert "sre" in result.reason and "platform" in result.reason


def test_an_approval_of_a_required_role_passes_and_names_the_approver():
    result = check(approvals=(approval("sre", "oncall@example.org"),))
    assert result.outcome == PASS
    assert result.details == {"approved_by": "oncall@example.org", "role": "sre"}


def test_an_approval_of_another_role_does_not_count():
    assert check(approvals=(approval("owner"), approval("manager"))).outcome == HOLD


def test_an_approval_must_carry_a_name():
    assert check(approvals=(Approval("", "sre"), Approval("   ", "platform"))).outcome == HOLD


def test_automation_cannot_approve():
    assert check(approvals=(approval("sre", "ci-bot@example.org", "bot"),)).outcome == HOLD
    assert check(approvals=(approval("sre", "the-platform", "platform"),)).outcome == HOLD


def test_one_good_approval_among_others_is_enough():
    assert check(approvals=(approval("owner"), approval("platform", "p@example.org"))).outcome == PASS


def test_the_required_roles_come_from_the_policy():
    raw = raw_policy()
    raw["actions"]["open_revert_pr"]["approval_roles"] = ["manager"]
    policy = shipped_policy(actions=raw["actions"])
    assert check(policy, approvals=(approval("sre"),)).outcome == HOLD
    assert check(policy, approvals=(approval("manager"),)).outcome == PASS


def test_an_action_that_needs_no_approval_passes_and_says_so():
    raw = raw_policy()
    raw["actions"]["open_revert_pr"]["approval_roles"] = []
    result = check(shipped_policy(actions=raw["actions"]))
    assert result.outcome == PASS and "no approval" in result.reason


def test_an_action_the_policy_does_not_know_is_refused():
    assert check(action="delete_namespace").outcome == REFUSE
