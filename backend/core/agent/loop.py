"""The bounded agent loop.

Each step asks the model for its next tool call, checks it, runs it and feeds the result
back, until a proposal passes the output checks or the loop must stop. The guardrails are
code here and in the tools, outside the model:

- control: the kill switch and an operator takeover are checked before every step and
  again before a tool runs;
- tool: only allowlisted tools, one call per step, arguments checked against the tool's
  JSON schema; an unknown tool or bad arguments is a recorded rejection, not a crash;
- input: text in a tool result that reads like an instruction is flagged and withheld;
  tool results are data and never steer the loop;
- output and policy: a proposal goes through the checks its tool names;
- budget: steps, tool calls, tokens and wall-clock seconds per incident, and the same
  call with the same arguments made more often than the policy allows (a loop).

A breach, the kill switch or a takeover stops the loop and returns an escalation with the
trajectory. The loop never writes incident state: it returns an outcome and the caller
decides. Time comes from the injected monotonic function only.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple

from core.agent import schema
from core.agent.policy import AgentPolicy
from core.agent.trajectory import GuardrailDecision, TrajectoryStep, bounded_arguments, canonical, digest
from core.reasoning.contract import Violation


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: Mapping[str, Any]
    terminal: bool = False          # a proposal tool: an accepted call ends the loop


@dataclass(frozen=True)
class ToolResult:
    data: Any
    summary: str = ""
    flags: Tuple[Tuple[str, str], ...] = ()   # (record id, where): text that reads like an instruction


@dataclass(frozen=True)
class Verdict:
    """The answer of a proposal tool's output checks."""

    accepted: bool
    value: Any = None
    violations: Tuple[Violation, ...] = ()


@dataclass(frozen=True)
class Tool:
    spec: ToolSpec
    run: Optional[Callable[[Mapping[str, Any]], ToolResult]] = None   # read tools
    check: Optional[Callable[[str], Verdict]] = None                   # proposal tools: raw arguments in


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: str                  # raw JSON text from the model: untrusted


@dataclass(frozen=True)
class ModelTurn:
    available: bool
    calls: Tuple[ToolCall, ...] = ()
    reasoning_summary: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    failure: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    native: Tuple[Mapping[str, Any], ...] = ()   # adapter-specific items to send back next turn


@dataclass(frozen=True)
class Feedback:
    call_id: str                    # "" for a note that answers no call
    tool: str
    content: Mapping[str, Any]


@dataclass(frozen=True)
class Exchange:
    turn: ModelTurn
    feedback: Tuple[Feedback, ...]


@dataclass(frozen=True)
class Briefing:
    task: str
    incident_id: str
    context: Mapping[str, Any]      # data, projected by the caller
    tools: Tuple[ToolSpec, ...]


class AgentModel(Protocol):
    name: str

    def next_turn(self, briefing: Briefing, history: Sequence[Exchange]) -> ModelTurn:
        """The model's next tool call. Never raises: a failure is `available=False`."""
        ...


class Controls(Protocol):
    def kill_switch_active(self) -> bool:
        ...

    def taken_over(self) -> bool:
        ...


class NoControls:
    def kill_switch_active(self) -> bool:
        return False

    def taken_over(self) -> bool:
        return False


@dataclass(frozen=True)
class Usage:
    steps: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def plus(self, other: "Usage") -> "Usage":
        return Usage(self.steps + other.steps, self.tool_calls + other.tool_calls,
                     self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens,
                     round(self.seconds + other.seconds, 3))

    def to_dict(self) -> Dict[str, Any]:
        return {"steps": self.steps, "tool_calls": self.tool_calls, "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens, "tokens": self.tokens, "seconds": round(self.seconds, 3)}


@dataclass(frozen=True)
class Outcome:
    status: str                     # proposed | escalated | model_failed
    reason: str                     # the stop or failure code; "" when proposed
    stopped_by: str                 # budget | kill-switch | takeover | model | ""
    tool: str                       # the proposal tool whose call was accepted
    value: Any
    steps: Tuple[TrajectoryStep, ...]
    usage: Usage                    # this run only
    model_metadata: Mapping[str, Any] = field(default_factory=dict)


def fingerprint(name: str, raw: str) -> str:
    try:
        body = canonical(json.loads(raw))
    except (TypeError, ValueError, RecursionError):
        body = (raw or "").strip()
    return digest([name, body])[:16]


def _parse(raw: str) -> Tuple[Any, str]:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError, RecursionError) as exc:
        return None, f"arguments are not JSON: {type(exc).__name__}"
    if not isinstance(value, dict):
        return None, "arguments must be a JSON object"
    return value, ""


def _rejection(decisions: Sequence[GuardrailDecision]) -> Dict[str, Any]:
    return {"status": "rejected", "violations": [
        {"layer": d.layer, "code": d.code, "detail": d.detail} for d in decisions if d.outcome in ("reject", "stop")]}


def run_agent(
    *,
    briefing: Briefing,
    model: AgentModel,
    tools: Mapping[str, Tool],
    policy: AgentPolicy,
    monotonic: Callable[[], float],
    controls: Controls = NoControls(),
    prior: Usage = Usage(),
    prior_fingerprints: Optional[Mapping[str, int]] = None,
    on_step: Callable[[TrajectoryStep], None] = lambda step: None,
) -> Outcome:
    allowed = {name: tool for name, tool in tools.items() if name in policy.allowed_tools}
    started = monotonic()
    run = Usage()
    steps: List[TrajectoryStep] = []
    history: List[Exchange] = []
    counts: Dict[str, int] = dict(prior_fingerprints or {})
    chain = digest(["briefing", briefing.task, briefing.incident_id, briefing.context,
                    [spec.name for spec in briefing.tools]])
    metadata: Dict[str, Any] = {}

    def elapsed() -> float:
        return max(0.0, monotonic() - started)

    def total() -> Usage:
        return prior.plus(replace(run, seconds=elapsed()))

    def keep(step: TrajectoryStep) -> None:
        steps.append(step)
        on_step(step)

    def finish(status: str, reason: str, stopped_by: str, tool: str = "", value: Any = None) -> Outcome:
        return Outcome(status, reason, stopped_by, tool, value, tuple(steps), replace(run, seconds=round(elapsed(), 3)),
                       dict(metadata))

    def stop_entry(layer: str, code: str, detail: str) -> TrajectoryStep:
        return TrajectoryStep(
            index=len(steps) + 1, input_digest=chain, reasoning_summary="", tool=None, call_id="", arguments=None,
            fingerprint="", result_digest="", result_summary=detail, outcome="stopped",
            decisions=(GuardrailDecision(layer, code, "stop", detail),),
        )

    def control_stop() -> Optional[Tuple[str, str]]:
        if controls.kill_switch_active():
            return "kill-switch", "the kill switch is on: the agent stops and nothing it proposed is used"
        if controls.taken_over():
            return "takeover", "an operator took over this incident"
        return None

    def budget_stop() -> Optional[Tuple[str, str]]:
        used = total()
        if used.steps >= policy.max_steps:
            return "step-budget", f"{used.steps} of {policy.max_steps} steps used"
        if used.tokens >= policy.max_tokens:
            return "token-budget", f"{used.tokens} of {policy.max_tokens} tokens used"
        if used.seconds >= policy.max_seconds:
            return "time-budget", f"{math.floor(used.seconds)} of {policy.max_seconds} seconds used"
        if used.tool_calls >= policy.max_tool_calls:
            return "tool-call-budget", f"{used.tool_calls} of {policy.max_tool_calls} tool calls used"
        return None

    while True:
        stop = control_stop()
        if stop:
            keep(stop_entry("control", *stop))
            return finish("escalated", stop[0], stop[0])
        stop = budget_stop()
        if stop:
            keep(stop_entry("budget", *stop))
            return finish("escalated", stop[0], "budget")

        step_started = monotonic()
        try:
            turn = model.next_turn(briefing, tuple(history))
        except Exception as exc:  # the port says adapters never raise; the loop holds even if one does
            turn = ModelTurn(False, failure=f"model-error:{type(exc).__name__}")
        input_tokens = max(0, int(turn.input_tokens or 0))
        output_tokens = max(0, int(turn.output_tokens or 0))
        run = replace(run, steps=run.steps + 1, input_tokens=run.input_tokens + input_tokens,
                      output_tokens=run.output_tokens + output_tokens)
        metadata.update(turn.metadata or {})
        index = len(steps) + 1

        def entry(**fields: Any) -> TrajectoryStep:
            base = dict(index=index, input_digest=chain, reasoning_summary=(turn.reasoning_summary or "")[:600],
                        tool=None, call_id="", arguments=None, fingerprint="", result_digest="", result_summary="",
                        outcome="rejected", decisions=(), input_tokens=input_tokens, output_tokens=output_tokens,
                        duration_ms=int(round((monotonic() - step_started) * 1000)))
            base.update(fields)
            return TrajectoryStep(**base)

        if not turn.available:
            failure = turn.failure or "model-unavailable"
            keep(entry(outcome="model_failed", result_summary=failure,
                       decisions=(GuardrailDecision("model", failure, "stop", "the model gave no usable answer"),)))
            return finish("model_failed", failure, "model")

        used = total()
        after_call = None
        if used.tokens > policy.max_tokens:
            after_call = ("token-budget", f"{used.tokens} of {policy.max_tokens} tokens used by this answer")
        elif used.seconds > policy.max_seconds:
            after_call = ("time-budget", f"{math.floor(used.seconds)} of {policy.max_seconds} seconds used")

        if not turn.calls:
            decisions = [GuardrailDecision("tool", "no-tool-call", "reject", "each step must call one allowlisted tool")]
            if after_call:
                decisions.append(GuardrailDecision("budget", after_call[0], "stop", after_call[1]))
            content = _rejection(decisions)
            keep(entry(outcome="no_call", decisions=tuple(decisions), result_digest=digest(content),
                       result_summary="no tool call"))
            if after_call:
                return finish("escalated", after_call[0], "budget")
            history.append(Exchange(turn, (Feedback("", "", content),)))
            chain = digest([chain, steps[-1].result_digest])
            continue

        call, extra = turn.calls[0], turn.calls[1:]
        run = replace(run, tool_calls=run.tool_calls + len(turn.calls))
        decisions: List[GuardrailDecision] = []
        feedback: List[Feedback] = []
        for other in extra:
            note = GuardrailDecision("tool", "one-call-per-step", "reject", f"{other.name[:60]} was not run")
            decisions.append(note)
            feedback.append(Feedback(other.call_id, other.name, _rejection([note])))

        parsed, parse_problem = _parse(call.arguments)
        arguments = bounded_arguments(call.arguments, parsed)
        mark = fingerprint(call.name, call.arguments)
        counts[mark] = counts.get(mark, 0) + 1
        tool = allowed.get(call.name)
        terminal = bool(tool and tool.spec.terminal)

        breach = after_call
        if breach is None and total().tool_calls > policy.max_tool_calls:
            breach = ("tool-call-budget", f"{total().tool_calls} of {policy.max_tool_calls} tool calls requested")
        if breach is None and counts[mark] > policy.max_identical_plans:
            kind = "identical-plan-loop" if terminal else "identical-call-loop"
            breach = (kind, f"the same call was made {counts[mark]} times; at most {policy.max_identical_plans} allowed")

        outcome, value, result, summary = "rejected", None, None, ""
        if tool is None:
            decisions.append(GuardrailDecision("tool", "tool-not-allowed", "reject",
                                               f"{call.name[:60]!r} is not an allowlisted tool"))
        elif terminal:
            decisions.append(GuardrailDecision("tool", "allowlisted", "pass", call.name))
            verdict = tool.check(call.arguments)
            if verdict.accepted:
                decisions.append(GuardrailDecision("output", "accepted", "pass", "every output check passed"))
                outcome, value, summary = "accepted", verdict.value, "proposal accepted by the output checks"
            else:
                decisions.extend(GuardrailDecision(v.layer, v.code, "reject", (v.detail or "")[:200])
                                 for v in verdict.violations)
                summary = "proposal rejected: " + ", ".join(sorted({f"{v.layer}/{v.code}" for v in verdict.violations}))
        else:
            decisions.append(GuardrailDecision("tool", "allowlisted", "pass", call.name))
            problems = [parse_problem] if parse_problem else schema.check(parsed, tool.spec.parameters)
            if problems:
                decisions.append(GuardrailDecision("tool", "invalid-arguments", "reject", "; ".join(problems)[:300]))
            else:
                decisions.append(GuardrailDecision("tool", "arguments-valid", "pass", ""))

        if breach is None:
            stop = control_stop()
            if stop:
                decisions.append(GuardrailDecision("control", stop[0], "stop", stop[1]))
                keep(entry(tool=call.name, call_id=call.call_id, arguments=arguments, fingerprint=mark,
                           outcome="stopped", decisions=tuple(decisions), result_summary=stop[1]))
                return finish("escalated", stop[0], stop[0])

        if breach is not None:
            decisions.append(GuardrailDecision("budget", breach[0], "stop", breach[1]))
            content = _rejection(decisions)
            keep(entry(tool=call.name, call_id=call.call_id, arguments=arguments, fingerprint=mark,
                       outcome="stopped", decisions=tuple(decisions), result_digest=digest(content),
                       result_summary=breach[1]))
            return finish("escalated", breach[0], "budget")

        if outcome == "accepted":
            keep(entry(tool=call.name, call_id=call.call_id, arguments=arguments, fingerprint=mark,
                       outcome="accepted", decisions=tuple(decisions), result_digest=digest(value),
                       result_summary=summary))
            return finish("proposed", "", "", call.name, value)

        if tool is not None and not terminal and not any(d.outcome == "reject" for d in decisions
                                                         if d.layer == "tool" and d.code != "one-call-per-step"):
            try:
                result = tool.run(parsed)
            except Exception as exc:  # a failing query is a recorded rejection, not a crash
                decisions.append(GuardrailDecision("tool", "tool-failed", "reject", type(exc).__name__))
            else:
                outcome, summary = "executed", result.summary
                for record_id, where in result.flags:
                    decisions.append(GuardrailDecision(
                        "input", "untrusted-instruction", "flag",
                        f"{record_id} ({where}): instruction-like text withheld from the model and not followed"))

        if outcome == "executed":
            content = {"status": "ok", "data": result.data}
            if result.flags:
                content["withheld_instruction_like_text"] = sorted({record for record, _ in result.flags})
        else:
            content = _rejection(decisions)
            summary = summary or "call rejected: " + ", ".join(
                sorted({f"{d.layer}/{d.code}" for d in decisions if d.outcome == "reject"}))
        feedback.insert(0, Feedback(call.call_id, call.name, content))
        keep(entry(tool=call.name, call_id=call.call_id, arguments=arguments, fingerprint=mark, outcome=outcome,
                   decisions=tuple(decisions), result_digest=digest(content), result_summary=summary[:300],
                   extra_calls=tuple(other.name[:60] for other in extra)))
        history.append(Exchange(turn, tuple(feedback)))
        chain = digest([chain, mark, steps[-1].result_digest])
