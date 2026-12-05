"""The agent's trajectory in PostgreSQL, its read route, the operator page, the operator
stops the loop checks before each step, and agent.yaml under the configuration store."""
import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from django.contrib.auth.models import Group, User
from django.test import Client

from adapters.persistence import automation, handoff
from adapters.persistence.models import EventRecord, HandoffIncident
from adapters.reasoning import agent_runner
from adapters.reasoning.agent_openai import OpenAIAgentModel
from adapters.reasoning.agent_runner import _compact_finding, run_agent_job
from adapters.reasoning.agent_trajectory import stream_of
from adapters.config.store import ConfigUnavailable
from adapters.reasoning.contracts import ReasoningFailure
from config import container as composition

pytestmark = [pytest.mark.db, pytest.mark.django_db]
DATASET = "corrected/scenario-A"
SHIPPED = Path(__file__).resolve().parents[2] / "config"


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    for name in ("OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_SERVICE_TIER"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def incident():
    return handoff.start(DATASET, actor="on-call", idempotency_key="agent-trajectory")


def packet_of(row):
    return HandoffIncident.objects.get(pk=row["id"]).packet


def investigate(row):
    return run_agent_job("investigator", packet_of(row), incident_id=row["id"])


def operator(username, *groups):
    user = User.objects.create_user(username, password="test-only-operator-passphrase")
    for group in groups:
        user.groups.add(Group.objects.get_or_create(name=group)[0])
    client = Client()
    client.force_login(user)
    return client


def test_each_step_is_stored_in_the_incident_agent_stream(incident):
    result = investigate(incident)
    stream = stream_of(incident["id"])
    assert result["provider"]["trajectory_stream"] == stream == f"agent:{incident['id']}"
    events = list(EventRecord.objects.filter(stream_id=stream).order_by("version"))
    assert [event.type for event in events][0] == "agent_run_started"
    assert [event.type for event in events][-1] == "agent_run_finished"
    steps = [event for event in events if event.type == "agent_step"]
    assert len(steps) == result["provider"]["steps"]
    assert all(event.actor == "agent" for event in events)
    assert [event.version for event in events] == list(range(1, len(events) + 1))


def test_the_route_needs_a_signed_in_operator(incident):
    investigate(incident)
    response = Client().get(f"/incidents/{incident['id']}/trajectory")
    assert response.status_code == 401 and response.json()["error"] == "authentication-required"
    nobody = operator("no-groups")
    assert nobody.get(f"/incidents/{incident['id']}/trajectory").status_code == 403


def test_an_owner_of_another_service_gets_the_same_404_as_for_the_incident(incident):
    investigate(incident)
    other = operator("other-owner", "owner:some-other-service")
    trajectory = other.get(f"/incidents/{incident['id']}/trajectory")
    detail = other.get(f"/incidents/{incident['id']}")
    assert trajectory.status_code == detail.status_code == 404
    assert trajectory.json()["error"] == detail.json()["error"] == "not-found"


@pytest.mark.parametrize("groups", [("sre",), ("platform",), ("owner",)])
def test_an_operator_who_may_read_the_incident_reads_the_steps_in_order(incident, groups):
    result = investigate(incident)
    groups = tuple(f"owner:{incident['scope']}" if group == "owner" else group for group in groups)
    response = operator("reader", *groups).get(f"/incidents/{incident['id']}/trajectory")
    assert response.status_code == 200
    body = response.json()
    assert body["stream"] == f"agent:{incident['id']}" and body["incident_id"] == incident["id"]
    steps = body["steps"]
    assert [step["index"] for step in steps] == list(range(1, len(steps) + 1))
    assert [step["version"] for step in steps] == sorted(step["version"] for step in steps)
    assert steps[-1]["tool"] == "propose_attribution" and steps[-1]["outcome"] == "accepted"
    assert len(steps) == result["provider"]["steps"]
    for step in steps:
        assert {"index", "input_digest", "reasoning_summary", "tool", "arguments", "result_digest",
                "guardrail_decisions", "duration_ms", "tokens"} <= set(step)
    run = body["runs"][0]
    assert run["task"] == "investigator" and run["finished"]["outcome"] == "proposed"
    assert run["budget"]["max_steps"] == 12


def test_an_unknown_incident_is_not_found():
    response = operator("sre-reader", "sre").get("/incidents/00000000-0000-0000-0000-000000000000/trajectory")
    assert response.status_code == 404


def test_the_operator_page_shows_the_steps(incident):
    sre = operator("sre-viewer", "sre")
    before = sre.get(f"/operator/{incident['id']}")
    assert before.status_code == 200 and b"Agent trajectory" not in before.content
    investigate(incident)
    page = sre.get(f"/operator/{incident['id']}").content.decode("utf-8")
    assert "Agent trajectory" in page and f"agent:{incident['id']}" in page
    for tool in ("list_changes", "query_metrics", "query_logs", "propose_attribution"):
        assert f"<code>{tool}</code>" in page
    assert "Ended with <code>propose_attribution</code> accepted" in page


def test_a_takeover_stops_the_loop_at_the_next_step(incident):
    version = automation.snapshot(incident["id"])["version"]
    automation.change(active=True, version=version, actor="sre-1", role="sre", rationale="taking this one",
                      incident_id=incident["id"])
    with pytest.raises(ReasoningFailure) as raised:
        investigate(incident)
    assert raised.value.code == "agent-takeover" and not raised.value.retryable
    steps = EventRecord.objects.filter(stream_id=stream_of(incident["id"]), type="agent_step")
    assert [step.payload["guardrail_decisions"][0]["code"] for step in steps] == ["takeover"]


def test_the_kill_switch_stops_the_loop_at_the_next_step(incident):
    version = automation.snapshot()["version"]
    automation.change(active=True, version=version, actor="sre-1", role="sre", rationale="stop everything")
    with pytest.raises(ReasoningFailure) as raised:
        investigate(incident)
    assert raised.value.code == "agent-kill-switch"
    finished = EventRecord.objects.get(stream_id=stream_of(incident["id"]), type="agent_run_finished")
    assert (finished.payload["outcome"], finished.payload["stopped_by"]) == ("escalated", "kill-switch")


def scripted_hosted_model(*calls):
    """The hosted adapter with its HTTP exchange replaced: one canned response per step."""
    answers = list(calls)

    def exchange(payload, api_key):
        name, arguments, usage = answers.pop(0)
        return {"id": "resp_test", "status": "completed", "model": "test-model", "usage": usage,
                "output": [{"type": "function_call", "id": f"fc_{len(answers)}", "call_id": f"call_{len(answers)}",
                            "name": name, "arguments": json.dumps(arguments)}]}

    return OpenAIAgentModel(api_key="test-only-key", model="test-model", transport=exchange)


def test_the_overview_counts_the_loop_steps_rejections_and_tokens(incident):
    packet = packet_of(incident)
    model = scripted_hosted_model(
        ("run_shell", {"command": "true"}, {"input_tokens": 1000, "output_tokens": 10}),
        ("list_changes", {"object_name": None, "lookback_minutes": None}, {"input_tokens": 1200, "output_tokens": 20}),
        ("propose_attribution", _compact_finding(packet), {"input_tokens": 1500, "output_tokens": 300}),
    )
    run_agent_job("investigator", packet, incident_id=incident["id"], model=model)
    body = operator("sre-overview", "sre").get("/overview?range=1h").json()
    kpis = body["kpis"]
    assert (kpis["agent_steps"], kpis["agent_rejected"], kpis["agent_tokens"]) == (3, 1, 1010 + 1220 + 1800)
    assert {"name": "tool: tool-not-allowed", "count": 1} in body["guards"]


def test_a_stop_before_the_model_is_asked_is_counted_as_a_rejection_not_a_step(incident):
    version = automation.snapshot()["version"]
    automation.change(active=True, version=version, actor="sre-1", role="sre", rationale="stop everything")
    with pytest.raises(ReasoningFailure):
        investigate(incident)
    kpis = operator("sre-overview", "sre").get("/overview?range=1h").json()["kpis"]
    assert (kpis["agent_steps"], kpis["agent_rejected"], kpis["agent_tokens"]) == (0, 1, 0)


def test_with_loop_agent_the_worker_investigates_through_the_loop(incident, monkeypatch):
    box = composition.container()
    agent_box = replace(box, ports=replace(box.ports, reasoning_loop="agent"))
    monkeypatch.setattr(agent_runner, "container", lambda: agent_box)
    assert handoff.process_one(incident_id=incident["id"]) is True
    finding = handoff.detail(incident["id"])["finding"]
    provider = finding["provider"]
    assert provider["adapter"] == "agent:rules" and provider["trajectory_stream"] == stream_of(incident["id"])
    steps = EventRecord.objects.filter(stream_id=stream_of(incident["id"]), type="agent_step")
    assert steps.count() == provider["steps"] >= 2
    assert finding["change_ids"] == _compact_finding(packet_of(incident))["change_ids"]


def test_a_loop_stop_in_the_worker_fails_the_job_without_a_retry(incident, monkeypatch):
    box = composition.container()
    agent_box = replace(box, ports=replace(box.ports, reasoning_loop="agent"))
    monkeypatch.setattr(agent_runner, "container", lambda: agent_box)
    tight = replace(box.agent_policy(), max_steps=2)
    monkeypatch.setattr(composition.Container, "agent_policy", lambda self: tight)
    assert handoff.process_one(incident_id=incident["id"]) is True
    detail = handoff.detail(incident["id"])
    assert detail["state"] == "DEGRADED"
    [job] = detail["jobs"]
    assert (job["status"], job["error_code"]) == ("failed", "agent-step-budget")
    finished = EventRecord.objects.get(stream_id=stream_of(incident["id"]), type="agent_run_finished")
    assert finished.payload["reason"] == "step-budget"


# --- agent.yaml under the configuration store ------------------------------------------

@pytest.fixture
def agent_file(tmp_path, settings):
    path = tmp_path / "agent.yaml"
    shutil.copy(SHIPPED / "agent.yaml", path)
    settings.AGENT_CONFIG = path
    composition.configuration.forget()
    yield path
    composition.configuration.forget()


def edit(path, change):
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def agent_entry(client):
    files = client.get("/status").json()["configuration"]["files"]
    return next(item for item in files if item["name"] == "agent")


BAD = {
    "unknown key": (lambda doc: doc["budget"].update(max_stepz=40), "unknown key"),
    "wrong type": (lambda doc: doc["budget"].update(max_tokens="lots"), "max_tokens"),
    "out of range": (lambda doc: doc["budget"].update(max_steps=0), "max_steps"),
}


@pytest.mark.parametrize("case", sorted(BAD))
def test_a_bad_agent_file_is_rejected_and_the_last_valid_budget_is_kept(client, agent_file, case):
    edit(agent_file, lambda doc: doc["budget"].update(max_steps=9))
    box = composition.container()
    assert box.agent_policy().max_steps == 9
    assert agent_entry(client)["state"] == "valid"

    change, expected = BAD[case]
    edit(agent_file, change)
    assert box.agent_policy().max_steps == 9
    entry = agent_entry(client)
    assert (entry["file"], entry["state"], entry["serving"]) == ("agent.yaml", "rejected", "last_valid")
    assert expected in entry["reason"]
    assert "agent.yaml" in client.get("/slo")["X-Configuration-Rejected"]


def test_an_agent_file_that_never_loaded_is_reported_unavailable(client, agent_file):
    agent_file.write_text("budget: [not, a, mapping\n", encoding="utf-8")
    entry = agent_entry(client)
    assert (entry["state"], entry["serving"]) == ("unavailable", "nothing")
    with pytest.raises(ConfigUnavailable):
        composition.container().agent_policy()
