"""The chain: fixed order, all eight recorded, the first non-pass decides."""
import pytest

from core.safety.chain import SafetyChain, error_code
from core.safety.model import HOLD, PASS, REFUSE, Correction
from core.safety.policy import GUARDS
from tests.safety_support import ago, approval, argocd, human_change, raw_policy, shipped_policy, subject


def run(policy=None, **overrides):
    return SafetyChain(policy or shipped_policy()).run(subject(**overrides))


def test_the_shipped_order_is_the_eight_guards_as_listed():
    assert shipped_policy().order == GUARDS
    assert [r.guard for r in run().results] == list(GUARDS)


def test_with_nothing_in_the_way_only_the_missing_approval_holds():
    result = run()
    assert [r.outcome for r in result.results] == [PASS] * 7 + [HOLD]
    assert (result.deciding_guard, result.outcome) == ("approval", HOLD)


def test_with_an_approval_every_guard_passes_and_none_decides():
    result = run(approvals=(approval("sre"),))
    assert result.outcome == PASS and result.deciding_guard is None
    assert all(r.outcome == PASS for r in result.results)


def test_all_eight_are_recorded_after_the_first_non_pass():
    result = run(target_changes=(human_change(at=ago(minutes=5), message="EMERGENCY-1: cap"),), kill_switch=True)
    assert len(result.results) == 8
    by_name = {r.guard: r.outcome for r in result.results}
    assert by_name["human_recency"] == HOLD and by_name["emergency"] == HOLD
    assert by_name["autonomy"] == HOLD and by_name["approval"] == HOLD
    assert result.deciding_guard == "human_recency"


def test_the_first_non_pass_decides_even_when_a_later_guard_refuses():
    result = run(target_changes=(human_change(at=ago(minutes=5)),), applied_keys=frozenset({"plan-1"}))
    assert (result.deciding_guard, result.outcome) == ("human_recency", HOLD)
    assert {r.guard: r.outcome for r in result.results}["idempotency"] == REFUSE


def test_a_refusal_decides_when_everything_before_it_passes():
    seen = (Correction("LOG-9", "argocd", ago(minutes=2), "log"),)
    result = run(controllers=(argocd(self_heal=True),), reapplies=seen)
    assert (result.deciding_guard, result.outcome) == ("self_heal", REFUSE)


def test_the_holds_an_acknowledgement_ends_are_listed_cleared_or_not():
    recent = (human_change(at=ago(minutes=5), message="EMERGENCY-1: cap"),)
    open_holds = run(target_changes=recent, ownership_declared=False, controllers=())
    assert [r.guard for r in open_holds.clearable_holds] == ["human_recency", "emergency", "self_heal"]
    assert open_holds.deciding_guard == "human_recency"

    partly = run(target_changes=recent, approvals=(approval("sre", names=("human_recency",)),))
    assert [r.guard for r in partly.clearable_holds] == ["human_recency", "emergency"]
    assert partly.deciding_guard == "emergency"

    names = ("human_recency", "emergency")
    done = run(target_changes=recent, approvals=(approval("platform", names=names),))
    assert [r.guard for r in done.clearable_holds] == ["human_recency", "emergency"]
    assert done.outcome == PASS and done.deciding_guard is None
    assert [r.acknowledged for r in done.results] == [True, True] + [False] * 6


def test_the_approval_guard_and_holds_no_acknowledgement_ends_are_not_clearable():
    stopped = run(kill_switch=True)
    assert stopped.clearable_holds == ()
    assert {r.guard for r in stopped.results if r.outcome == HOLD} == {"autonomy", "approval"}


def test_an_approval_does_not_reach_past_a_refusal_or_the_kill_switch():
    seen = (Correction("LOG-9", "argocd", ago(minutes=2), "log"),)
    names = ("human_recency", "emergency", "self_heal", "sync_window", "autonomy", "idempotency", "blast_radius")
    refused = run(controllers=(argocd(self_heal=True),), reapplies=seen, approvals=(approval("sre", names=names),))
    assert (refused.deciding_guard, refused.outcome) == ("self_heal", REFUSE)
    stopped = run(kill_switch=True, approvals=(approval("sre", names=names),))
    assert (stopped.deciding_guard, stopped.outcome) == ("autonomy", HOLD)


def test_the_order_is_read_from_the_policy():
    raw = raw_policy()
    raw["order"] = list(reversed(raw["order"]))
    result = run(shipped_policy(order=raw["order"]), target_changes=(human_change(at=ago(minutes=5)),))
    assert [r.guard for r in result.results] == list(reversed(GUARDS))
    assert result.deciding_guard == "approval"


@pytest.mark.parametrize("guard, code", [
    ("approval", "approval-missing"), ("human_recency", "recent-human-change"),
    ("emergency", "emergency-change"), ("self_heal", "controller-conflict"),
    ("sync_window", "sync-window"), ("idempotency", "already-applied"),
    ("blast_radius", "blast-radius"), ("autonomy", "autonomy-level"),
    ("rollback_target", "invalid-rollback-target"),
])
def test_each_deciding_guard_has_its_own_error_code(guard, code):
    assert error_code(guard) == code
    assert len({error_code(name) for name in GUARDS + ("rollback_target",)}) == 9


def test_a_hold_of_the_ownership_guard_has_its_own_code():
    assert error_code("self_heal", HOLD) == "ownership-not-established"
    assert error_code("self_heal", REFUSE) == "controller-conflict"
    assert error_code("human_recency", HOLD) == "recent-human-change"
