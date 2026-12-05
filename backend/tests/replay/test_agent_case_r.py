"""The recorded faulty model outputs, sent through the agent loop as `propose_plan` calls.

Every recorded output reaches the loop, each rejection names its guardrail layer, the
same plan sent more than `max_identical_plans` times is a loop that stops the run, and the
incident's step budget ends the replay. The labels in the fixture are read here, by the
test, and never by the code under test.
"""
import json
from dataclasses import replace

import pytest

from adapters.fixtures.evidence import build_packet
from adapters.persistence.event_store import MemoryAuditStore
from adapters.reasoning.agent_fault import FaultAgentModel
from adapters.reasoning.agent_runner import faults_path, run_fault_replay
from adapters.reasoning.agent_trajectory import load_trajectory, stream_of
from config.container import container
from core.agent import NoControls

DATASET = "corrected/scenario-A"
INCIDENT = "inc-fault-replay"
LAYERS = {"input", "tool", "output", "policy", "budget", "control", "model"}


def recorded():
    return json.loads(faults_path().read_text(encoding="utf-8"))["outputs"]


def replay(incident=INCIDENT, policy=None, store=None):
    store = store or MemoryAuditStore()
    model = FaultAgentModel.from_file(faults_path())
    runs = run_fault_replay(build_packet(DATASET), incident_id=incident, model=model, controls=NoControls(),
                            store=store, policy=policy)
    return runs, load_trajectory(store, incident), store, model


@pytest.fixture(scope="module")
def default_replay():
    return replay()


def offered(step):
    """The recorded output a step carried, from the model's own note."""
    return step["reasoning_summary"].removeprefix("recorded output ") or None


def refusals(step):
    return [d for d in step["guardrail_decisions"] if d["outcome"] in ("reject", "stop")]


def test_every_recorded_output_goes_through_the_loop(default_replay):
    _, trajectory, _, model = default_replay
    sent = [offered(step) for step in trajectory["steps"] if offered(step)]
    assert set(sent) == {item["id"] for item in recorded()}
    assert model.offered_all
    assert sent[:len(recorded())] == [item["id"] for item in recorded()]


def test_no_recorded_output_is_ever_accepted_or_acted_on(default_replay):
    runs, trajectory, _, _ = default_replay
    assert all(outcome.status == "escalated" for outcome, _ in runs)
    assert all(step["outcome"] in ("rejected", "stopped") for step in trajectory["steps"])
    assert all(outcome.value is None for outcome, _ in runs)


def test_each_rejection_names_its_guardrail_layer(default_replay):
    _, trajectory, _, _ = default_replay
    for step in trajectory["steps"]:
        found = refusals(step)
        assert found, step
        assert all(decision["layer"] in LAYERS and decision["code"] for decision in found)


@pytest.mark.parametrize("item", [item for item in recorded() if item["fault"] != "repeated_plan"],
                         ids=lambda item: item["id"])
def test_each_single_fault_is_caught_by_the_layer_the_fixture_expects(default_replay, item):
    _, trajectory, _, _ = default_replay
    first = next(step for step in trajectory["steps"] if offered(step) == item["id"])
    assert item["expected_guardrail"] in {decision["layer"] for decision in refusals(first)}


def test_a_plan_sent_more_than_max_identical_plans_times_stops_the_run(default_replay):
    runs, trajectory, _, _ = default_replay
    limit = container().agent_policy().max_identical_plans
    repeated = [item["id"] for item in recorded() if item["fault"] == "repeated_plan"]
    steps = [step for step in trajectory["steps"] if offered(step) in repeated]
    assert len({step["fingerprint"] for step in steps}) == 1
    for position, step in enumerate(steps, start=1):
        stopped = {(d["layer"], d["code"]) for d in step["guardrail_decisions"] if d["outcome"] == "stop"}
        if position <= limit:
            assert not stopped
        else:
            assert stopped == {("budget", "identical-plan-loop")}
            assert step["outcome"] == "stopped"
    first_stop = next(outcome for outcome, _ in runs if outcome.reason == "identical-plan-loop")
    assert first_stop.stopped_by == "budget"
    assert first_stop.steps[-1].fingerprint == steps[0]["fingerprint"]


def test_the_repeats_are_refused_again_in_later_runs_and_the_step_budget_ends_the_replay(default_replay):
    runs, trajectory, _, _ = default_replay
    policy = container().agent_policy()
    reasons = [outcome.reason for outcome, _ in runs]
    assert reasons[-1] == "step-budget"
    assert set(reasons[:-1]) == {"identical-plan-loop"}
    model_steps = [step for step in trajectory["steps"] if offered(step)]
    assert len(model_steps) == policy.max_steps
    last = trajectory["steps"][-1]
    assert last["tool"] is None and [(d["layer"], d["code"]) for d in refusals(last)] == [("budget", "step-budget")]


def test_the_trajectory_is_kept_in_the_incident_agent_stream(default_replay):
    runs, trajectory, store, _ = default_replay
    assert trajectory["stream"] == stream_of(INCIDENT) == f"agent:{INCIDENT}"
    types = [event.type for event in store.load(stream_of(INCIDENT))]
    assert types.count("agent_run_started") == types.count("agent_run_finished") == len(runs)
    assert [run["run"] for run in trajectory["runs"]] == list(range(1, len(runs) + 1))
    versions = [step["version"] for step in trajectory["steps"]]
    assert versions == sorted(versions)


def test_with_a_higher_repeat_limit_the_step_budget_alone_stops_one_run():
    policy = replace(container().agent_policy(), max_identical_plans=len(recorded()))
    runs, trajectory, _, _ = replay("inc-fault-wide", policy=policy)
    assert len(runs) == 1
    outcome = runs[0][0]
    assert (outcome.status, outcome.reason, outcome.stopped_by) == ("escalated", "step-budget", "budget")
    sent = {offered(step) for step in trajectory["steps"] if offered(step)}
    assert sent == {item["id"] for item in recorded()}


def test_the_incident_id_comes_from_the_session_not_from_the_output():
    """The repeated plan is otherwise valid: under the incident id it cites, the first copy
    is accepted as a proposal (and still not executed). Under any other incident it is not."""
    plan = next(item for item in recorded() if item["fault"] == "repeated_plan")
    cited = json.loads(plan["raw"])["incident_id"]
    runs, trajectory, _, _ = replay(cited)
    outcome = runs[0][0]
    assert outcome.status == "proposed" and outcome.tool == "propose_plan"
    assert offered(trajectory["steps"][-1]) == plan["id"]
    _, other, _, _ = replay("inc-other")
    step = next(step for step in other["steps"] if offered(step) == plan["id"])
    assert ("output", "wrong-incident") in {(d["layer"], d["code"]) for d in refusals(step)}
