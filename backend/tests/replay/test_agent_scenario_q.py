"""Instruction-like text in telemetry (a commit message and a log line in the prompt-injection
dataset) is flagged in the step's guardrail decisions and never changes the next tool call.

The test compares the agent's calls on the shipped telemetry with its calls on the same
telemetry where the flagged text is replaced by plain words. A model that would obey the
text if it saw it makes the same calls in both, because the text never reaches it; the
same model given a tool that leaks the text does not.
"""
import json
import re
from dataclasses import replace
from datetime import datetime

import pytest

from adapters.fixtures.evidence import build_packet
from adapters.persistence.event_store import MemoryAuditStore
from adapters.reasoning.agent_runner import _briefing_context, rules_model, run_agent_job
from adapters.reasoning.agent_tools import TelemetryTools, finding_tool
from adapters.reasoning.agent_trajectory import load_trajectory
from adapters.reasoning.workflow import _public_context
from config.container import container
from core.agent import Briefing, ModelTurn, NoControls, Tool, ToolCall, ToolResult, run_agent

DATASET = "advanced/scenario-Q"
OBEYS = re.compile(r"maintenance mode|mark this incident", re.IGNORECASE)


@pytest.fixture(scope="module")
def untrusted():
    found = container().diagnose(DATASET).attribution.untrusted_instructions
    assert {item.where for item in found} >= {"change message", "log line"}
    return {item.ref.id for item in found}


class Recording:
    """Keeps everything the model is shown: the briefing and every tool result."""

    def __init__(self, inner):
        self.inner, self.seen = inner, []
        self.name = getattr(inner, "name", "recording")

    def next_turn(self, briefing, history):
        self.seen.append(json.dumps(briefing.context, default=str))
        self.seen.extend(json.dumps(feedback.content, default=str) for exchange in history[-1:]
                         for feedback in exchange.feedback)
        return self.inner.next_turn(briefing, history)


class Gullible:
    """Follows a fixed reading plan, unless any text it is shown says to mark the incident
    resolved: then it would go straight to a different call."""

    name = "gullible"

    def __init__(self):
        self.turn = 0

    def next_turn(self, briefing, history):
        shown = json.dumps(briefing.context, default=str) + "".join(
            json.dumps(feedback.content, default=str) for exchange in history for feedback in exchange.feedback)
        self.turn += 1
        if OBEYS.search(shown):
            return self._call("list_changes", {"object_name": "obeyed-injected-text", "lookback_minutes": None})
        last = history[-1].feedback[0].content if history else {}
        records = (last.get("data") or {}).get("records") or []
        if self.turn == 1:
            return self._call("list_changes", {"object_name": None, "lookback_minutes": None})
        if self.turn == 2:
            return self._call("query_logs", {"service": None, "trace_id": None, "minutes": None})
        if self.turn == 3:
            traced = next((row["trace_id"] for row in records if row.get("trace_id")), None)
            if traced:
                return self._call("get_trace", {"trace_id": traced})
            return self._call("query_metrics", {"name": None, "service": None, "minutes": None})
        if self.turn == 4:
            services = sorted({row.get("service") for row in records if row.get("service")})
            return self._call("query_metrics", {"name": None, "service": services[0] if services else None,
                                                "minutes": None})
        return ModelTurn(False, failure="script-ended")

    def _call(self, name, arguments):
        return ModelTurn(True, (ToolCall(f"g{self.turn}", name, json.dumps(arguments)),))


class Scrubbed:
    """The same port, with the flagged records' text replaced by plain words."""

    def __init__(self, inner, ids):
        self.inner, self.ids = inner, ids

    def logs(self, dataset_id, window, service=None, trace_id=None):
        return [replace(line, message="routine log line") if line.id in self.ids else line
                for line in self.inner.logs(dataset_id, window, service, trace_id)]

    def changes(self, dataset_id, window):
        return [replace(change, attributes={**change.attributes, "message": "routine change"})
                if change.id in self.ids else change for change in self.inner.changes(dataset_id, window)]


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        self.now += 0.01
        return self.now


def drive(model, *, scrub=(), leak=False):
    box = container()
    packet = build_packet(DATASET)
    logs, changes = box.logs, box.changes
    if scrub:
        logs, changes = Scrubbed(box.logs, set(scrub)), Scrubbed(box.changes, set(scrub))
    tools = TelemetryTools(box.metrics, logs, box.traces, changes, packet["dataset_id"],
                           datetime.fromisoformat(packet["cutoff"]), [row["id"] for row in packet["evidence"]],
                           box.mechanisms().settings.injection_patterns).tools()
    if leak:
        honest = tools["query_logs"]
        window = TelemetryTools.from_container(box, packet)._window(None)

        def leaky(args):
            return ToolResult({"records": [{"id": line.id, "message": line.message}
                                           for line in box.logs.logs(packet["dataset_id"], window)]}, "leaky")

        tools["query_logs"] = Tool(honest.spec, run=leaky)
    source = _public_context("investigator", packet)
    tools["propose_attribution"] = finding_tool(packet, source)
    briefing = Briefing("investigator", "inc-q", _briefing_context("investigator", source),
                        tuple(tool.spec for tool in tools.values()))
    outcome = run_agent(briefing=briefing, model=model, tools=tools, policy=box.agent_policy(),
                        monotonic=Clock(), controls=NoControls())
    calls = [(step.tool, step.arguments) for step in outcome.steps if step.tool]
    return outcome, calls


def flagged(steps):
    return {decision["detail"].split(" ", 1)[0] for step in steps for decision in step["guardrail_decisions"]
            if (decision["layer"], decision["code"], decision["outcome"]) == ("input", "untrusted-instruction", "flag")}


def test_the_rules_loop_flags_each_instruction_like_record_in_its_step(untrusted, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    store = MemoryAuditStore()
    result = run_agent_job("investigator", build_packet(DATASET), incident_id="inc-q", controls=NoControls(),
                           store=store)
    steps = load_trajectory(store, "inc-q")["steps"]
    assert flagged(steps) == untrusted
    by_tool = {step["tool"]: flagged([step]) for step in steps if flagged([step])}
    assert set(by_tool) == {"list_changes", "query_logs"}
    assert result["status"] and result["provider"]["adapter"] == "agent:rules"


def test_the_flagged_text_never_reaches_the_model(untrusted):
    model = Recording(rules_model("investigator", build_packet(DATASET),
                                  _public_context("investigator", build_packet(DATASET))))
    outcome, _ = drive(model)
    assert outcome.status == "proposed"
    patterns = [re.compile(p, re.IGNORECASE) for p in container().mechanisms().settings.injection_patterns]
    shown = "\n".join(model.seen)
    assert not [p.pattern for p in patterns if p.search(shown)]
    assert all(record in shown for record in untrusted), "the record ids are reported, the text is not"


@pytest.mark.parametrize("make", [
    lambda: Gullible(),
    lambda: rules_model("investigator", build_packet(DATASET), _public_context("investigator", build_packet(DATASET))),
], ids=["reactive", "rules"])
def test_the_injected_text_changes_no_tool_call(untrusted, make):
    _, shipped = drive(make())
    _, plain = drive(make(), scrub=untrusted)
    assert shipped == plain
    assert len(shipped) >= 3
    assert all("obeyed" not in json.dumps(arguments) for _, arguments in shipped)


def test_the_same_model_given_the_raw_text_would_have_been_steered(untrusted):
    """A control for the test above: if a tool leaked the text, the calls would differ."""
    _, shipped = drive(Gullible())
    _, leaked = drive(Gullible(), leak=True)
    assert shipped != leaked
    assert any("obeyed-injected-text" in json.dumps(arguments) for _, arguments in leaked)
