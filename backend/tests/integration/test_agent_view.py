"""GET /agent: the shape the console's Agent page reads, the same sign-in as /history,
and an owner who sees only incidents of their own services."""
import pytest
from django.test import Client

from adapters.persistence.models import EventRecord
from tests.integration.test_investigator_handoff import signed_in, start  # noqa: F401

pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]

KEYS = {"config", "levels", "adapters", "usage", "guardrail_layers", "history", "can_edit", "edit_reason"}


def test_without_a_session_the_agent_page_needs_a_sign_in():
    response = Client().get("/agent")
    assert response.status_code == 401 and response.json()["error"] == "authentication-required"


def test_the_agent_view_has_the_console_shape_and_the_configured_limits():
    sre = signed_in("on-call-sre", "sre")
    view = sre.get("/agent").json()
    assert set(view) == KEYS
    config = view["config"]
    assert set(config) >= {"reasoning", "autonomy", "tools", "budgets", "approvals"}
    assert config["budgets"]["max_agent_steps"] == 12 and config["budgets"]["max_tokens"] == 60000
    assert config["approvals"] == {"timeout_minutes": 10, "on_timeout": "escalate"}
    assert config["autonomy"]["per_action"]["circuit_break_single_route"] == "L3"
    assert config["autonomy"]["default"] == "L1" and config["autonomy"]["kill_switch"] is False
    assert [level["id"] for level in view["levels"]] == ["L0", "L1", "L2", "L3"]
    assert {adapter["id"] for adapter in view["adapters"]} == {"rules", "llm", "fault"}
    assert [layer["id"] for layer in view["guardrail_layers"]] == ["input", "tool", "output", "policy", "budget"]
    assert set(view["usage"]) == {"steps", "rejected", "tokens", "max_steps_used", "actions_last_hour", "per_incident"}
    assert view["can_edit"] is False and view["edit_reason"]


def test_a_level_change_is_in_the_history_and_an_owner_sees_only_their_service():
    sre = signed_in("on-call-sre", "sre")
    incident = start(sre)
    EventRecord.objects.create(stream_id=incident["id"], version=999, type="autonomy_level_changed",
                               actor="on-call-sre", occurred_at=EventRecord.objects.first().occurred_at,
                               payload={"from": None, "to": "L2", "role": "sre", "rationale": "drill"})
    changes = sre.get("/agent").json()["history"]
    assert any("autonomy default L1 → L2" in line for item in changes for line in item["changes"])
    stranger = signed_in("someone-else", "owner:another-service")
    assert all("autonomy" not in line for item in stranger.get("/agent").json()["history"] for line in item["changes"])
