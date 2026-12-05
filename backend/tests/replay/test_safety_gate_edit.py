"""The safety chain for an edited plan and for the incident's own autonomy level, over
corrected Case A. The edited values are what the guards and the rollback-target check see."""
from types import SimpleNamespace

import pytest

from adapters.persistence import safety_gate
from adapters.persistence.handoff import HandoffError

DATASET = "corrected/scenario-A"
CUTOFF = "2026-12-03T02:05:00+06:00"
CONNECTIONS = "trafficPolicy.connectionPool.tcp.maxConnections"
PENDING = "trafficPolicy.connectionPool.http.http1MaxPendingRequests"
BOTH = ["human_recency", "self_heal"]


def patch(connections="200", pending="1024"):
    return [{"field": CONNECTIONS, "to_value": connections}, {"field": PENDING, "to_value": pending}]


def values(rows):
    return {row["field"]: row["to_value"] for row in rows}


def release(rows=None, **facts):
    return safety_gate.check_release(
        dataset_id=DATASET, cutoff=CUTOFF, patch=rows or patch(), actor="p.eng@example.org", role="platform",
        acknowledged=BOTH, kill_switch=False, **facts,
    )


def edit(rows, given=None):
    return safety_gate.check_edit(dataset_id=DATASET, cutoff=CUTOFF, patch=rows,
                                  values=values(rows) if given is None else given, kill_switch=False)


def code_of(call, *args, **kwargs):
    with pytest.raises(HandoffError) as caught:
        call(*args, **kwargs)
    return caught.value


def test_an_edited_patch_matches_only_when_the_chain_is_given_the_edited_values():
    edited = patch(connections="150")
    assert code_of(release, edited).code == "plan-mismatch"
    record = release(edited, values=values(edited))
    assert record["outcome"] == "proceed" and record["cleared_holds"] == BOTH
    assert record["plan_key"] != release()["plan_key"]


def test_an_edit_is_checked_now_and_its_holds_are_left_to_the_release():
    record = edit(patch(connections="150"))
    assert record["outcome"] == "hold" and record["clearable_holds"] == BOTH
    assert record["rollback_target"]["outcome"] == "pass" and len(record["guards"]) == 8


def test_an_edit_to_a_value_below_the_legal_minimum_is_refused_by_the_rollback_target_check():
    error = code_of(edit, patch(connections="0"))
    assert (error.code, error.status) == ("invalid-rollback-target", 409)
    assert error.details["deciding_guard"] == "rollback_target"
    assert any("maxConnections" in reason for reason in error.details["reasons"])


def test_an_edit_on_a_field_the_action_does_not_set_is_a_mismatch():
    rows = patch() + [{"field": "spec.replicas", "to_value": "3"}]
    assert code_of(edit, rows).code == "plan-mismatch"


def test_the_incident_autonomy_level_reaches_every_check():
    error = code_of(release, autonomy_level="L0")
    assert (error.code, error.details["deciding_guard"]) == ("autonomy-level", "autonomy")
    assert release(autonomy_level="L1")["level"] == "L1"
    shown = safety_gate.current_holds(DATASET, CUTOFF, kill_switch=False, autonomy_level="L0")
    autonomy, = [guard for guard in shown["guards"] if guard["guard"] == "autonomy"]
    assert autonomy["outcome"] == "hold" and autonomy["details"]["source"] == "incident"
    recorded = safety_gate.review_record(DATASET, CUTOFF, False, autonomy_level="L0")
    assert next(g for g in recorded["guards"] if g["guard"] == "autonomy")["outcome"] == "hold"


def test_incident_facts_carry_the_values_only_once_the_plan_was_edited():
    incident = SimpleNamespace(proposal={"patch": patch(connections="150")}, autonomy_level="L2")
    assert safety_gate.incident_facts(incident) == {"values": None, "autonomy_level": "L2"}
    incident.proposal["edits"] = [{"by": "someone", "after": {CONNECTIONS: "150"}}]
    assert safety_gate.incident_facts(incident) == {"values": values(patch(connections="150")), "autonomy_level": "L2"}
    assert safety_gate.incident_facts(SimpleNamespace(proposal=None, autonomy_level=None)) == {
        "values": None, "autonomy_level": None,
    }
