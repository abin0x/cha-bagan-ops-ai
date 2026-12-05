"""Per-incident autonomy level, the L2 approval of an L3 action, the L3 action that runs
with no named approval, the approval timeout in the policy, and edited plan values."""
import pytest

from core.safety.chain import SafetyChain
from core.safety.facts import with_values
from core.safety.guards.approval import ApprovalGuard
from core.safety.guards.autonomy import Autonomy
from core.safety.model import BY_APPROVAL, BY_LEVEL, HOLD, PASS, FieldChange
from core.safety.policy import SafetyPolicyError
from tests.safety_support import approval, raw_policy, shipped_policy, subject

BREAK = "circuit_break_single_route"
ROUTE = "route/payments-api POST /v1/charges"


def route_subject(**overrides):
    from tests.safety_support import ago, bot_change

    defaults = dict(action=BREAK, target=ROUTE, changes=(FieldChange("circuit_breaker", "open"),),
                    target_changes=(bot_change(at=ago(hours=3), undone_by_action=False),), objects=(ROUTE,))
    return subject(**{**defaults, **overrides})


def autonomy(**overrides):
    return Autonomy(shipped_policy()).check(route_subject(**overrides))


def approval_guard(**overrides):
    return ApprovalGuard(shipped_policy()).check(route_subject(**overrides))


def test_the_shipped_l3_action_is_idempotent_reversible_and_needs_no_approval_from_l3():
    rule = shipped_policy().action(BREAK)
    assert (rule.level, rule.path, rule.idempotent, rule.reversible, rule.without_approval_at) == (
        "L3", "direct", True, True, "L3")
    assert shipped_policy().action("open_revert_pr").without_approval_at is None


def test_the_incident_level_replaces_the_policy_level_and_says_so():
    result = Autonomy(shipped_policy()).check(subject(action="roll_back", autonomy_level="L2"))
    assert result.outcome == PASS and result.details["current"] == "L2" and result.details["source"] == "incident"
    assert Autonomy(shipped_policy()).check(subject(action="roll_back")).details["source"] == "policy"


def test_the_kill_switch_beats_the_incident_level():
    result = autonomy(autonomy_level="L3", kill_switch=True)
    assert result.outcome == HOLD and result.cleared_by == BY_LEVEL
    assert result.details["current"] == "L0" and result.details["source"] == "kill_switch"


def test_an_incident_lowered_to_l0_holds_even_a_pull_request():
    result = Autonomy(shipped_policy()).check(subject(action="open_revert_pr", autonomy_level="L0"))
    assert result.outcome == HOLD and result.cleared_by == BY_LEVEL


def test_at_l2_the_l3_action_is_held_for_the_approval_of_this_exact_action():
    result = autonomy(autonomy_level="L2")
    assert result.outcome == HOLD and result.cleared_by == BY_APPROVAL
    assert "approves this exact action" in result.reason
    approved = autonomy(autonomy_level="L2", approvals=(approval("sre"),))
    assert approved.outcome == PASS and approved.details["approved_by"] == "oncall@example.org"


def test_at_l1_no_approval_lets_an_action_on_the_cluster_run():
    result = autonomy(autonomy_level="L1", approvals=(approval("sre"),))
    assert result.outcome == HOLD and result.cleared_by == BY_LEVEL


def test_an_approval_by_a_role_the_action_does_not_list_does_not_count():
    assert autonomy(autonomy_level="L2", approvals=(approval("owner"),)).outcome == HOLD


def test_at_l3_the_action_needs_no_named_approval_but_at_l2_it_does():
    assert approval_guard(autonomy_level="L3").outcome == PASS
    held = approval_guard(autonomy_level="L2")
    assert held.outcome == HOLD and held.cleared_by == BY_APPROVAL


def test_a_git_change_waits_for_a_person_at_every_level():
    result = ApprovalGuard(shipped_policy()).check(subject(action="open_revert_pr", autonomy_level="L3"))
    assert result.outcome == HOLD


def test_the_kill_switch_takes_away_the_unattended_run():
    assert approval_guard(autonomy_level="L3", kill_switch=True).outcome == HOLD


def test_the_whole_chain_holds_at_l2_and_passes_at_l3_on_the_same_action():
    chain = SafetyChain(shipped_policy())
    at_two = chain.run(route_subject(autonomy_level="L2"))
    assert at_two.deciding_guard == "autonomy" and at_two.deciding.outcome == HOLD
    at_three = chain.run(route_subject(autonomy_level="L3"))
    assert at_three.deciding is None, [(r.guard, r.outcome, r.reason) for r in at_three.results]


def test_a_human_change_on_the_route_minutes_ago_still_holds_the_l3_action():
    from tests.safety_support import ago, human_change

    recent = (human_change(at=ago(minutes=5), undone_by_action=False),)
    result = SafetyChain(shipped_policy()).run(route_subject(autonomy_level="L3", target_changes=recent))
    assert result.deciding_guard == "human_recency"


@pytest.mark.parametrize("entry, message", [
    ({"level": "L1", "path": "git", "approval_roles": ["sre"], "idempotent": True, "reversible": True,
      "without_approval_at": "L3"}, "direct"),
    ({"level": "L3", "path": "direct", "approval_roles": ["sre"], "idempotent": False, "reversible": True,
      "without_approval_at": "L3"}, "idempotent"),
    ({"level": "L3", "path": "direct", "approval_roles": ["sre"], "idempotent": True, "reversible": True,
      "without_approval_at": "L2"}, "below"),
    ({"level": "L3", "path": "direct", "approval_roles": ["sre"], "idempotent": "yes"}, "true or false"),
])
def test_an_action_that_could_run_unattended_without_being_safe_to_is_rejected(entry, message):
    raw = raw_policy()
    raw["actions"]["bad_action"] = entry
    with pytest.raises(SafetyPolicyError, match=message):
        shipped_policy(actions=raw["actions"])


def test_the_approval_timeout_is_read_from_the_policy_and_only_escalates():
    from datetime import timedelta

    policy = shipped_policy()
    assert policy.approval_timeout == timedelta(minutes=10) and policy.on_approval_timeout == "escalate"
    assert shipped_policy(approval_timeout={"after": "2m"}).approval_timeout == timedelta(minutes=2)
    with pytest.raises(SafetyPolicyError, match="on_timeout"):
        shipped_policy(approval_timeout={"on_timeout": "approve"})
    with pytest.raises(SafetyPolicyError, match="unknown key"):
        shipped_policy(approval_timeout={"auto_approve": True})


def test_edited_values_change_the_plan_key_and_never_add_a_field():
    original = subject(changes=(FieldChange("spec.limit", "200", "CHG-1"), FieldChange("spec.pending", "1024", "CHG-1")))
    edited = with_values(original, {"spec.limit": "150"})
    assert [(c.field, c.to_value, c.undoes) for c in edited.changes] == [
        ("spec.limit", "150", "CHG-1"), ("spec.pending", "1024", "CHG-1")]
    assert edited.plan_key != original.plan_key
    with pytest.raises(ValueError, match="spec.other"):
        with_values(original, {"spec.other": "1"})


def test_asking_for_an_action_is_not_approving_it():
    from core.safety.model import Approval

    asked = Approval("oncall@example.org", "sre", acknowledged=("human_recency",), approves=False)
    held = autonomy(autonomy_level="L2", approvals=(asked,))
    assert held.outcome == HOLD and held.cleared_by == BY_APPROVAL
    assert route_subject(approvals=(asked,)).acknowledged_by("human_recency", ("sre",)) == asked
