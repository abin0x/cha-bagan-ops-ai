"""The safety chain at the moment of a release, over corrected Case A (the controlled target).

The release names the holds it acknowledges; the gate evaluates the chain again and lets
the release through only when every hold a person may clear is named by a role allowed
to clear it, and nothing else stands in the way."""
import pytest

from adapters.persistence import safety_gate
from adapters.persistence.handoff import HandoffError
from config.container import Container, container
from tests.safety_support import shipped_policy

DATASET = "corrected/scenario-A"
CUTOFF = "2026-12-03T02:05:00+06:00"
PATCH = [
    {"field": "trafficPolicy.connectionPool.tcp.maxConnections", "to_value": "200"},
    {"field": "trafficPolicy.connectionPool.http.http1MaxPendingRequests", "to_value": "1024"},
]
BOTH = ["human_recency", "self_heal"]


def release(acknowledged=None, *, role="platform", patch=PATCH, kill_switch=False):
    return safety_gate.check_release(
        dataset_id=DATASET, cutoff=CUTOFF, patch=patch, actor="p.eng@example.org", role=role,
        acknowledged=acknowledged, kill_switch=kill_switch,
    )


def refused(**kwargs):
    with pytest.raises(HandoffError) as caught:
        release(**kwargs)
    return caught.value


@pytest.fixture
def policy(monkeypatch):
    """Replace the shipped safety policy for one test."""
    def use(**sections):
        changed = shipped_policy(**sections)
        monkeypatch.setattr(Container, "safety_policy", lambda self: changed)
    return use


def test_the_holds_shown_before_the_release_are_the_ones_a_person_may_clear():
    shown = safety_gate.current_holds(DATASET, CUTOFF, kill_switch=False)
    assert [hold["guard"] for hold in shown["clearable"]] == BOTH
    assert shown["deciding_guard"] == "human_recency" and shown["outcome"] == "hold"
    assert all("platform" in hold["roles"] for hold in shown["clearable"])


def test_a_release_without_acknowledgement_is_answered_with_the_deciding_guards_code_and_reasons():
    error = refused()
    assert (error.code, error.status) == ("recent-human-change", 409)
    holds = {hold["guard"]: hold for hold in error.details["holds"]}
    assert error.details["clearable_holds"] == BOTH
    assert holds["human_recency"]["details"]["age_minutes"] == 9
    assert holds["human_recency"]["details"]["principal"]
    assert any("9 minutes" in reason for reason in error.details["reasons"])
    assert refused(acknowledged=[]).code == "recent-human-change"


def test_naming_every_hold_lets_the_release_through_and_records_who_cleared_them():
    record = release(BOTH)
    assert record["outcome"] == "proceed"
    assert record["cleared_holds"] == BOTH
    assert (record["cleared_by"], record["cleared_role"]) == ("p.eng@example.org", "platform")
    assert [guard["guard"] for guard in record["guards"]][0] == "human_recency" and len(record["guards"]) == 8
    assert record["decision_time"].startswith("2026-12-03T02:05:00")


def test_naming_fewer_or_other_holds_than_are_active_is_stale():
    assert refused(acknowledged=["human_recency"]).code == "stale-revision"
    assert refused(acknowledged=["human_recency", "self_heal", "emergency"]).code == "stale-revision"
    error = refused(acknowledged=["emergency"])
    assert error.code == "stale-revision" and error.details["clearable_holds"] == BOTH


def test_holds_that_changed_since_they_were_shown_are_stale(policy):
    # The window grows so that the change no longer counts as recent: only one hold is left.
    policy(human_recency={"window": "5m"})
    error = refused(acknowledged=BOTH)
    assert error.code == "stale-revision" and error.details["clearable_holds"] == ["self_heal"]
    assert release(["self_heal"])["cleared_holds"] == ["self_heal"]


def test_a_role_that_may_not_clear_a_hold_is_forbidden(policy):
    policy(human_recency={"cleared_by": ["sre"]})
    error = refused(acknowledged=BOTH)
    assert (error.code, error.status) == ("forbidden", 403)
    assert error.details["clearable_holds"] == BOTH


def test_a_refusal_is_not_cleared_by_any_acknowledgement(policy):
    policy(blast_radius={"max_fields": 1})
    error = refused(acknowledged=BOTH)
    assert (error.code, error.status) == ("blast-radius", 409)
    assert error.details["deciding_guard"] == "blast_radius"


def test_the_kill_switch_is_not_cleared_by_an_acknowledgement():
    error = refused(acknowledged=BOTH, kill_switch=True)
    assert error.code == "autonomy-level" and error.details["deciding_guard"] == "autonomy"


def test_a_role_outside_the_action_approvers_is_approval_missing(policy):
    policy(actions={
        "open_revert_pr": {"level": "L1", "path": "git", "approval_roles": ["manager"]},
        "roll_back": {"level": "L2", "path": "direct", "approval_roles": ["manager"]},
    })
    error = refused(acknowledged=BOTH)
    assert error.code == "approval-missing"


def test_a_patch_other_than_the_one_the_diagnosis_supports_is_refused():
    assert refused(acknowledged=BOTH, patch=PATCH[:1]).code == "plan-mismatch"
    other = [dict(PATCH[0], to_value="20"), PATCH[1]]
    assert refused(acknowledged=BOTH, patch=other).code == "plan-mismatch"


def test_an_acknowledgement_that_is_not_a_list_of_known_holds_is_rejected():
    for value in (["sync_window"], [3], {"human_recency": True}):
        error = refused(acknowledged=value)
        assert (error.code, error.status) == ("invalid-field", 422)


def test_the_gate_reads_the_policy_on_every_call(policy):
    assert release(BOTH)["outcome"] == "proceed"
    policy(autonomy={"level": "L0"})
    assert refused(acknowledged=BOTH).code == "autonomy-level"
    assert container().safety_policy().level == "L0"
