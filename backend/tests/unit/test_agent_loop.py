"""The bounded agent loop, with scripted models and tools. No network, no database."""
import json
from dataclasses import replace

import pytest

from core.agent import (
    AgentPolicy, Briefing, ModelTurn, Tool, ToolCall, ToolResult, ToolSpec, Usage, Verdict, run_agent,
)
from core.agent.schema import check
from core.reasoning.contract import Violation

READ = ToolSpec("query_metrics", "read", {
    "type": "object", "additionalProperties": False, "required": ["name", "minutes"],
    "properties": {"name": {"type": ["string", "null"]}, "minutes": {"type": ["integer", "null"], "minimum": 1}},
})
FINISH = ToolSpec("propose_plan", "finish", {"type": "object"}, terminal=True)
GOOD_PLAN = {"target": "svc", "ok": True}


class Clock:
    """A monotonic clock that moves only when told to."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Scripted:
    """Returns the given turns in order; the last one repeats."""

    name = "scripted"

    def __init__(self, *turns, clock=None, seconds_per_turn=0.0, on_turn=None):
        self.turns = list(turns)
        self.calls = 0
        self.seen = []
        self.clock = clock
        self.seconds = seconds_per_turn
        self.on_turn = on_turn

    def next_turn(self, briefing, history):
        self.seen.append(history)
        turn = self.turns[min(self.calls, len(self.turns) - 1)]
        self.calls += 1
        if self.clock is not None:
            self.clock.now += self.seconds
        if self.on_turn:
            self.on_turn(self.calls)
        return turn(self.calls) if callable(turn) else turn


def call(name, arguments, call_id="c", tokens=(0, 0)):
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return ModelTurn(True, (ToolCall(call_id, name, raw),), "summary", tokens[0], tokens[1])


def read_call(number, tokens=(0, 0)):
    return call("query_metrics", {"name": f"metric-{number}", "minutes": number}, f"c{number}", tokens)


class Tools:
    def __init__(self, flags=()):
        self.reads = []
        self.flags = flags

    def run(self, args):
        self.reads.append(args)
        return ToolResult({"records": [{"id": "MET-1", "value": 3}]}, "1 series", self.flags)

    def check(self, raw):
        value = json.loads(raw)
        if value == GOOD_PLAN:
            return Verdict(True, value)
        return Verdict(False, violations=(Violation("output", "invented-evidence", "X-9"),))

    def all(self):
        return {"query_metrics": Tool(READ, run=self.run), "propose_plan": Tool(FINISH, check=self.check)}


class Switch:
    def __init__(self):
        self.kill = False
        self.takeover = False

    def kill_switch_active(self):
        return self.kill

    def taken_over(self):
        return self.takeover


BRIEFING = Briefing("planner", "INC-1", {"scope": "svc"}, (READ, FINISH))
POLICY = AgentPolicy()


def run(model, tools=None, policy=POLICY, clock=None, **kwargs):
    tools = tools or Tools()
    stored = []
    outcome = run_agent(briefing=BRIEFING, model=model, tools=tools.all(), policy=policy,
                        monotonic=clock or Clock(), on_step=stored.append, **kwargs)
    assert list(outcome.steps) == stored          # every step is handed over as it happens
    return outcome, tools


def codes(step, outcome=None):
    return [(d.layer, d.code) for d in step.decisions if outcome is None or d.outcome == outcome]


# --- the normal path ---------------------------------------------------------------------------

def test_read_then_propose_ends_with_the_accepted_proposal():
    outcome, tools = run(Scripted(read_call(1), call("propose_plan", GOOD_PLAN)))
    assert (outcome.status, outcome.tool, outcome.value) == ("proposed", "propose_plan", GOOD_PLAN)
    assert [s.outcome for s in outcome.steps] == ["executed", "accepted"]
    assert [s.index for s in outcome.steps] == [1, 2]
    assert outcome.steps[0].input_digest != outcome.steps[1].input_digest
    assert outcome.steps[0].arguments == {"name": "metric-1", "minutes": 1}
    assert outcome.steps[0].result_digest and outcome.steps[0].result_summary == "1 series"
    assert ("tool", "arguments-valid") in codes(outcome.steps[0], "pass")
    assert ("output", "accepted") in codes(outcome.steps[1], "pass")
    assert tools.reads == [{"name": "metric-1", "minutes": 1}]


def test_the_model_sees_each_result_as_data_and_a_rejection_with_its_violations():
    model = Scripted(read_call(1), call("propose_plan", {"target": "other"}), call("propose_plan", GOOD_PLAN))
    outcome, _ = run(model)
    assert outcome.status == "proposed"
    first = model.seen[1][0].feedback[0].content
    assert first == {"status": "ok", "data": {"records": [{"id": "MET-1", "value": 3}]}}
    rejected = model.seen[2][1].feedback[0].content
    assert rejected["status"] == "rejected"
    assert rejected["violations"] == [{"layer": "output", "code": "invented-evidence", "detail": "X-9"}]


# --- tool guardrail --------------------------------------------------------------------------

def test_an_unknown_tool_is_a_recorded_rejection_and_the_loop_goes_on():
    outcome, tools = run(Scripted(call("kubectl_apply", {"manifest": "x"}), call("propose_plan", GOOD_PLAN)))
    assert outcome.status == "proposed"
    assert outcome.steps[0].outcome == "rejected"
    assert ("tool", "tool-not-allowed") in codes(outcome.steps[0], "reject")
    assert tools.reads == []


def test_a_tool_left_out_of_the_allowlist_is_refused_even_when_offered():
    policy = replace(POLICY, allowed_tools=("propose_plan",))
    outcome, tools = run(Scripted(read_call(1), call("propose_plan", GOOD_PLAN)), policy=policy)
    assert ("tool", "tool-not-allowed") in codes(outcome.steps[0], "reject")
    assert tools.reads == []


@pytest.mark.parametrize("arguments, problem", [
    ({"name": 7, "minutes": 1}, "arguments.name must be string or null"),
    ({"name": "m", "minutes": 0}, "arguments.minutes must be at least 1"),
    ({"name": "m"}, "arguments.minutes is required"),
    ({"name": "m", "minutes": 1, "shell": "rm -rf /"}, "arguments.shell is not an allowed argument"),
    ("{not json", "arguments are not JSON"),
    ("[1, 2]", "arguments must be a JSON object"),
])
def test_bad_arguments_are_a_recorded_rejection_and_the_tool_does_not_run(arguments, problem):
    outcome, tools = run(Scripted(call("query_metrics", arguments), call("propose_plan", GOOD_PLAN)))
    step = outcome.steps[0]
    assert step.outcome == "rejected"
    rejection = [d for d in step.decisions if d.code == "invalid-arguments"]
    assert rejection and problem in rejection[0].detail
    assert tools.reads == []
    assert outcome.status == "proposed"


def test_only_one_call_per_step_runs():
    turn = ModelTurn(True, (ToolCall("a", "query_metrics", json.dumps({"name": None, "minutes": None})),
                            ToolCall("b", "propose_plan", json.dumps(GOOD_PLAN))))
    model = Scripted(turn, call("propose_plan", GOOD_PLAN))
    outcome, tools = run(model)
    assert outcome.steps[0].extra_calls == ("propose_plan",)
    assert ("tool", "one-call-per-step") in codes(outcome.steps[0], "reject")
    assert len(tools.reads) == 1 and outcome.usage.tool_calls == 3
    assert [f.call_id for f in model.seen[1][0].feedback] == ["a", "b"]   # every call is answered


def test_a_turn_without_a_tool_call_is_rejected():
    outcome, _ = run(Scripted(ModelTurn(True, (), "thinking"), call("propose_plan", GOOD_PLAN)))
    assert outcome.steps[0].outcome == "no_call"
    assert ("tool", "no-tool-call") in codes(outcome.steps[0], "reject")


def test_a_failing_tool_is_a_rejection_not_a_crash():
    tools = Tools()

    def broken(args):
        raise RuntimeError("backend down")

    tools.run = broken
    outcome, _ = run(Scripted(read_call(1), call("propose_plan", GOOD_PLAN)), tools=tools)
    assert ("tool", "tool-failed") in codes(outcome.steps[0], "reject")
    assert outcome.status == "proposed"


# --- input guardrail -----------------------------------------------------------------------------

def test_instruction_like_text_is_flagged_and_only_its_record_id_reaches_the_model():
    model = Scripted(read_call(1), call("propose_plan", GOOD_PLAN))
    outcome, _ = run(model, tools=Tools(flags=(("LOG-7", "log line"),)))
    flags = [d for d in outcome.steps[0].decisions if d.layer == "input"]
    assert [(d.code, d.outcome) for d in flags] == [("untrusted-instruction", "flag")]
    assert "LOG-7" in flags[0].detail
    assert model.seen[1][0].feedback[0].content["withheld_instruction_like_text"] == ["LOG-7"]


# --- budget guardrail ---------------------------------------------------------------------------

def test_the_step_budget_stops_the_loop_and_escalates_with_the_trajectory():
    model = Scripted(*(read_call(n) for n in range(1, 40)))
    outcome, tools = run(model)
    assert (outcome.status, outcome.reason, outcome.stopped_by) == ("escalated", "step-budget", "budget")
    assert model.calls == 12 and len(tools.reads) == 12
    assert [s.outcome for s in outcome.steps] == ["executed"] * 12 + ["stopped"]
    assert codes(outcome.steps[-1]) == [("budget", "step-budget")]
    assert outcome.usage.steps == 12


def test_the_step_budget_counts_earlier_runs_of_the_same_incident():
    model = Scripted(*(read_call(n) for n in range(1, 40)))
    outcome, _ = run(model, prior=Usage(steps=11))
    assert model.calls == 1 and outcome.reason == "step-budget"


def test_the_tool_call_budget_stops_the_loop():
    two = lambda n: ModelTurn(True, (ToolCall(f"a{n}", "query_metrics", json.dumps({"name": f"x{n}", "minutes": n})),
                                     ToolCall(f"b{n}", "query_metrics", json.dumps({"name": f"y{n}", "minutes": n}))))
    outcome, tools = run(Scripted(two), policy=replace(POLICY, max_tool_calls=3))
    assert (outcome.status, outcome.reason) == ("escalated", "tool-call-budget")
    assert len(tools.reads) == 1
    assert codes(outcome.steps[-1], "stop") == [("budget", "tool-call-budget")]


def test_the_token_budget_stops_before_the_next_call():
    model = Scripted(*(read_call(n, tokens=(25_000, 5_000)) for n in range(1, 10)))
    outcome, tools = run(model)
    assert (outcome.status, outcome.reason) == ("escalated", "token-budget")
    assert model.calls == 2 and len(tools.reads) == 2
    assert outcome.usage.tokens == 60_000
    assert outcome.steps[0].input_tokens == 25_000 and outcome.steps[0].output_tokens == 5_000


def test_an_answer_that_overruns_the_token_budget_is_not_acted_on():
    model = Scripted(call("propose_plan", GOOD_PLAN, tokens=(58_000, 4_000)))
    outcome, _ = run(model)
    assert (outcome.status, outcome.reason) == ("escalated", "token-budget")
    assert outcome.value is None
    assert codes(outcome.steps[0], "stop") == [("budget", "token-budget")]


def test_the_wall_clock_budget_stops_the_loop_and_no_tool_runs_after_it():
    clock = Clock()
    model = Scripted(*(read_call(n) for n in range(1, 10)), clock=clock, seconds_per_turn=200)
    outcome, tools = run(model, clock=clock)
    assert (outcome.status, outcome.reason) == ("escalated", "time-budget")
    assert model.calls == 2 and len(tools.reads) == 1
    assert outcome.steps[-1].outcome == "stopped"


def test_a_repeated_identical_plan_is_a_loop_that_stops_the_agent():
    rejected = call("propose_plan", {"target": "other"})
    outcome, _ = run(Scripted(rejected))
    assert (outcome.status, outcome.reason, outcome.stopped_by) == ("escalated", "identical-plan-loop", "budget")
    assert len(outcome.steps) == 3
    assert codes(outcome.steps[2], "stop") == [("budget", "identical-plan-loop")]
    assert len({s.fingerprint for s in outcome.steps}) == 1


def test_the_same_plan_proposed_in_earlier_runs_counts_too():
    from core.agent import fingerprint

    mark = fingerprint("propose_plan", json.dumps(GOOD_PLAN))
    outcome, _ = run(Scripted(call("propose_plan", GOOD_PLAN)), prior_fingerprints={mark: 2})
    assert (outcome.status, outcome.reason) == ("escalated", "identical-plan-loop")
    assert outcome.value is None


def test_a_repeated_identical_query_is_a_loop_as_well():
    outcome, tools = run(Scripted(read_call(1)))
    assert outcome.reason == "identical-call-loop"
    assert len(tools.reads) == 2


# --- people stop it -------------------------------------------------------------------------------

def test_the_kill_switch_stops_the_loop_at_the_next_step():
    switch = Switch()

    def press(calls):
        if calls == 2:
            switch.kill = True

    model = Scripted(*(read_call(n) for n in range(1, 10)), on_turn=press)
    outcome, tools = run(model, controls=switch)
    assert (outcome.status, outcome.reason, outcome.stopped_by) == ("escalated", "kill-switch", "kill-switch")
    assert model.calls == 2 and len(tools.reads) == 1      # the call answered while the switch went on is not run
    assert codes(outcome.steps[-1], "stop") == [("control", "kill-switch")]


def test_a_takeover_stops_the_loop_before_the_next_step():
    switch = Switch()
    model = Scripted(*(read_call(n) for n in range(1, 10)))
    stored = []

    def take(step):
        stored.append(step)
        if len(stored) == 3:
            switch.takeover = True

    outcome = run_agent(briefing=BRIEFING, model=model, tools=Tools().all(), policy=POLICY, monotonic=Clock(),
                        controls=switch, on_step=take)
    assert (outcome.status, outcome.reason) == ("escalated", "takeover")
    assert model.calls == 3
    assert codes(outcome.steps[-1], "stop") == [("control", "takeover")]


def test_a_stop_before_the_first_step_calls_no_model():
    switch = Switch()
    switch.kill = True
    model = Scripted(read_call(1))
    outcome, _ = run(model, controls=switch)
    assert model.calls == 0 and outcome.reason == "kill-switch"


# --- model failures -------------------------------------------------------------------------

def test_a_model_failure_ends_the_run_with_its_code():
    outcome, _ = run(Scripted(ModelTurn(False, failure="provider_timeout")))
    assert (outcome.status, outcome.reason, outcome.stopped_by) == ("model_failed", "provider_timeout", "model")
    assert outcome.steps[0].outcome == "model_failed"


def test_a_model_that_raises_does_not_crash_the_loop():
    class Raising:
        name = "raising"

        def next_turn(self, briefing, history):
            raise RuntimeError("boom")

    outcome, _ = run(Raising())
    assert outcome.status == "model_failed" and outcome.reason == "model-error:RuntimeError"


# --- the schema checker ---------------------------------------------------------------------------

def test_the_schema_checker_reports_each_problem():
    schema = {"type": "object", "required": ["a"], "additionalProperties": False,
              "properties": {"a": {"type": "array", "maxItems": 1, "items": {"type": "string", "enum": ["x"]}},
                             "b": {"type": "string", "maxLength": 2, "pattern": "^[a-z]+$"}}}
    assert check({"a": ["x"], "b": "ok"}, schema) == []
    problems = check({"a": ["y", 1], "b": "TOO", "c": 1}, schema)
    assert "arguments.a allows at most 1 items" in problems
    assert "arguments.a[0] must be one of ['x']" in problems
    assert "arguments.a[1] must be string" in problems
    assert "arguments.b is longer than 2 characters" in problems
    assert "arguments.b does not match the allowed pattern" in problems
    assert "arguments.c is not an allowed argument" in problems
    assert check(True, {"type": "integer"}) == ["arguments must be integer"]
