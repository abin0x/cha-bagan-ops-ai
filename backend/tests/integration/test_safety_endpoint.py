"""The "safety" block of the diagnosis, through HTTP."""
import pytest

from adapters.persistence.models import AutomationControl
from core.safety.policy import GUARDS


def safety(client, dataset_id):
    response = client.get(f"/api/datasets/{dataset_id}/diagnosis")
    assert response.status_code == 200
    return response.json()["safety"]


def test_without_a_database_the_kill_switch_is_not_established_and_the_action_is_held(client):
    block = safety(client, "corrected/scenario-A")
    autonomy = next(g for g in block["guards"] if g["guard"] == "autonomy")
    assert autonomy["outcome"] == "hold" and "not established" in autonomy["reason"]
    assert block["autonomy"]["kill_switch"] is None
    assert block["outcome"] == "hold"


@pytest.mark.db
@pytest.mark.django_db
def test_the_block_names_every_guard_the_deciding_one_and_the_status(client):
    block = safety(client, "corrected/scenario-A")
    assert [g["guard"] for g in block["guards"]] == list(GUARDS)
    assert [g["position"] for g in block["guards"]] == list(range(1, 9))
    for guard in block["guards"]:
        assert guard["outcome"] in ("pass", "hold", "refuse") and guard["reason"]
        assert isinstance(guard["evidence"], list)
    assert (block["deciding_guard"], block["outcome"], block["status"]) == ("human_recency", "hold", "AWAITING_APPROVAL")
    assert block["error_code"] == "recent-human-change"
    assert block["action"]["action"] == "open_revert_pr" and block["action"]["level"] == "L1"
    assert block["action"]["offered"] is True and block["chain_run"] is True
    assert block["autonomy"] == {"configured_level": "L1", "level": "L1", "kill_switch": False}
    assert block["policy"]["human_recency_window_minutes"] == 30
    assert block["policy"]["human_recency_at_exactly_window"] == "pass"


@pytest.mark.db
@pytest.mark.django_db
def test_the_kill_switch_shows_L0_and_holds(client):
    AutomationControl.objects.update_or_create(name="kill-switch", defaults={"active": True, "version": 1})
    block = safety(client, "corrected/scenario-A")
    autonomy = next(g for g in block["guards"] if g["guard"] == "autonomy")
    assert autonomy["outcome"] == "hold" and autonomy["details"]["current"] == "L0"
    assert block["autonomy"] == {"configured_level": "L1", "level": "L0", "kill_switch": True}


@pytest.mark.db
@pytest.mark.django_db
def test_an_invalid_rollback_target_is_shown_as_not_offered(client):
    block = safety(client, "corrected/scenario-H")
    assert block["action"]["offered"] is False and block["chain_run"] is False and block["guards"] == []
    assert block["rollback_target"]["outcome"] == "refuse"
    assert (block["deciding_guard"], block["status"]) == ("rollback_target", "ESCALATED")


@pytest.mark.db
@pytest.mark.django_db
def test_no_revert_candidate_and_no_incident(client):
    none = safety(client, "corrected/scenario-D")
    assert none["action"] is None and none["chain_run"] is False and none["status"] == "ESCALATED"
    assert "no configuration change to revert" in none["reason"]
    quiet = safety(client, "advanced/scenario-J")
    assert quiet["applicable"] is False and quiet["status"] is None and quiet["outcome"] == "not_applicable"


@pytest.mark.db
@pytest.mark.django_db
def test_the_conflict_cites_both_sides(client):
    block = safety(client, "corrected/scenario-G")
    conflict = next(g for g in block["guards"] if g["guard"] == "self_heal")
    assert conflict["outcome"] == "refuse" and len(conflict["evidence"]) >= 2
    assert (block["status"], block["error_code"]) == ("ESCALATED", "controller-conflict")
