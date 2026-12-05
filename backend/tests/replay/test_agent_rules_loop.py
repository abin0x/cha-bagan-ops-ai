"""The agent loop on a shipped dataset with the deterministic rules model: no key, no network.

It reaches the same answers as the single-shot rules path through the read tools and the
existing output checks, answers in the shape the incident worker expects, and stops with
a non-retryable `agent-<reason>` failure when a budget is spent.
"""
from dataclasses import replace

import pytest

from adapters.fixtures.evidence import build_packet
from adapters.persistence.event_store import MemoryAuditStore
from adapters.reasoning import agent_runner
from adapters.reasoning.agent_openai import OpenAIAgentModel
from adapters.reasoning.agent_runner import _compact_finding, run_agent_job, run_reasoning
from adapters.reasoning.agent_trajectory import load_trajectory, stream_of
from adapters.reasoning.contracts import ReasoningFailure
from config.container import container
from core.agent import NoControls

DATASET = "corrected/scenario-A"
READ_TOOLS = {"query_metrics", "query_logs", "get_trace", "list_changes"}


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    for name in ("OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_SERVICE_TIER"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="module")
def packet():
    return build_packet(DATASET)


def finding_and_plan(packet, store, incident="inc-a"):
    finding = run_agent_job("investigator", packet, incident_id=incident, controls=NoControls(), store=store)
    reviewed = {key: value for key, value in finding.items() if key != "provider"}
    plan = run_agent_job("planner", {**packet, "reviewed_finding": reviewed, "finding_revision": 1},
                         incident_id=incident, controls=NoControls(), store=store)
    return finding, plan


def test_with_no_key_the_rules_model_investigates_through_the_read_tools_then_proposes(packet):
    store = MemoryAuditStore()
    finding = run_agent_job("investigator", packet, incident_id="inc-a", controls=NoControls(), store=store)
    expected = _compact_finding(packet)
    assert finding["change_ids"] == expected["change_ids"] and finding["change_ids"]
    steps = load_trajectory(store, "inc-a")["steps"]
    assert [step["tool"] for step in steps][-1] == "propose_attribution"
    assert {step["tool"] for step in steps[:-1]} <= READ_TOOLS and len(steps) >= 4
    assert all(step["outcome"] == "executed" for step in steps[:-1])
    assert steps[-1]["outcome"] == "accepted"


def test_the_answer_has_the_shape_the_incident_worker_expects(packet):
    store = MemoryAuditStore()
    finding = run_agent_job("investigator", packet, incident_id="inc-shape", controls=NoControls(), store=store)
    provider = finding["provider"]
    assert provider["adapter"] == "agent:rules" and provider["loop"] == "agent"
    assert isinstance(provider["tokens_used"], int)
    assert provider["trajectory_stream"] == stream_of("inc-shape") and provider["run"] == 1
    assert provider["steps"] == len(load_trajectory(store, "inc-shape")["steps"])


def test_the_planner_proposes_the_revert_of_the_reviewed_change(packet):
    store = MemoryAuditStore()
    finding, plan = finding_and_plan(packet, store)
    assert plan["status"] == "proposal"
    assert plan["change_ids"] == finding["change_ids"]
    runs = load_trajectory(store, "inc-a")["runs"]
    assert [run["task"] for run in runs] == ["investigator", "planner"]
    assert [step["tool"] for step in runs[1]["steps"]] == ["list_changes", "propose_plan"]


def test_a_spent_budget_is_a_non_retryable_agent_failure_with_the_trajectory(packet):
    store = MemoryAuditStore()
    tight = replace(container().agent_policy(), max_steps=2)
    with pytest.raises(ReasoningFailure) as raised:
        run_agent_job("investigator", packet, incident_id="inc-tight", controls=NoControls(), store=store,
                      policy=tight)
    assert raised.value.code == "agent-step-budget" and not raised.value.retryable
    assert raised.value.metadata["trajectory_stream"] == "agent:inc-tight"
    trajectory = load_trajectory(store, "inc-tight")
    assert len(trajectory["steps"]) == 3 and trajectory["runs"][0]["finished"]["reason"] == "step-budget"


def test_a_provider_failure_keeps_its_retry_class(packet):
    def busy(payload, key):
        raise ReasoningFailure("provider_rate_limited", {"retry_after_seconds": 3})

    model = OpenAIAgentModel(api_key="sk-test-not-real", model="test-model", transport=busy)
    with pytest.raises(ReasoningFailure) as raised:
        run_agent_job("investigator", packet, incident_id="inc-busy", controls=NoControls(),
                      store=MemoryAuditStore(), model=model)
    assert raised.value.code == "provider_rate_limited" and raised.value.retryable
    assert raised.value.metadata["retry_after_seconds"] == 3


def test_an_incident_id_is_required(packet):
    with pytest.raises(ReasoningFailure) as raised:
        run_agent_job("investigator", packet, incident_id=None, store=MemoryAuditStore())
    assert raised.value.code == "agent-incident-required"


def test_the_loop_setting_in_ports_chooses_the_path(packet, monkeypatch):
    box = container()
    assert box.ports.reasoning_loop == "single_shot"
    single = []
    monkeypatch.setattr(agent_runner, "propose", lambda task, packet, provider=None: single.append(task) or {"via": "single"})
    assert run_reasoning("investigator", packet, incident_id="inc-switch") == {"via": "single"}
    assert single == ["investigator"]

    store = MemoryAuditStore()
    agent_box = replace(box, ports=replace(box.ports, reasoning_loop="agent"), audit_store=store)
    monkeypatch.setattr(agent_runner, "container", lambda: agent_box)
    monkeypatch.setattr(agent_runner, "_default_controls", lambda incident_id: NoControls())
    result = run_reasoning("investigator", packet, incident_id="inc-switch")
    assert result["provider"]["adapter"] == "agent:rules"
    assert single == ["investigator"]
    assert load_trajectory(store, "inc-switch")["steps"]
