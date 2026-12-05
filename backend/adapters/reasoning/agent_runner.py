"""Incident reasoning through the bounded agent loop.

`run_reasoning` is what an incident job calls: the single-shot workflow or the agent loop,
as `reasoning.loop` in ports.yaml chooses. `run_agent_job` answers in the same shape as
`workflow.propose`: the checked finding or plan with a `provider` block, or a
`ReasoningFailure` whose code says why (a provider failure keeps its retry class; a stop
of the loop is `agent-<reason>` and is not retried). The trajectory of every run is kept
in the stream `agent:<incident id>` through the AuditStore port.

The model is the hosted one when a key and a model are configured, otherwise the
deterministic rules sequence. `run_fault_replay` drives the loop with the recorded outputs
of scenario R.
"""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from django.conf import settings

from adapters.fixtures.evidence import _owner, _rules_finding
from adapters.reasoning.agent_fault import FaultAgentModel
from adapters.reasoning.agent_openai import OpenAIAgentModel
from adapters.reasoning.agent_rules import RulesAgentModel, investigation_calls, planning_calls
from adapters.reasoning.agent_tools import TelemetryTools, finding_tool, plan_tool, proposal_tool
from adapters.reasoning.agent_trajectory import TrajectoryRecorder, stream_of
from adapters.reasoning.contracts import SCHEMAS, ReasoningFailure
from adapters.reasoning.workflow import RECORD_FIELDS, SECRET, _project, _public_context, propose
from config.container import container
from core.agent import AgentModel, AgentPolicy, Briefing, Controls, Outcome, Tool, run_agent
from core.agent.trajectory import digest
from core.ports import AuditStore
from core.reasoning.contract import ReasoningRequest

PASSED_ON = ("requested_service_tier", "service_tier", "retry_after_seconds", "response_id", "request_id")


def run_reasoning(task: str, packet: dict, *, provider=None, incident_id: Optional[str] = None,
                  single_shot: Optional[Callable[..., dict]] = None) -> dict:
    """The call an incident job makes. Same answer shape for both loops. `single_shot` is the
    one-request workflow the caller uses (by default `workflow.propose`)."""
    if container().ports.reasoning_loop == "agent":
        return run_agent_job(task, packet, incident_id=incident_id, provider=provider)
    return (single_shot or propose)(task, packet, provider=provider)


def _briefing_context(task: str, source: Mapping[str, Any]) -> Dict[str, Any]:
    """What the model is told at the start: the incident's frame and an index of the evidence
    store. Record contents come only through the tools."""
    evidence = source.get("evidence") or []
    context: Dict[str, Any] = {
        **_project({"scope", "cutoff"}, source),
        "impact": _project(RECORD_FIELDS["impact"], source.get("impact") or {}),
        "impact_record": next((row["id"] for row in evidence if row.get("kind") == "impact"), None),
        "directory": [_project({"service", "owner"}, row) for row in source.get("directory") or []],
        "gaps": [SECRET.sub("[redacted]", gap)[:240] for gap in (source.get("gaps") or [])[:16] if isinstance(gap, str)],
        "evidence_index": [{"id": row["id"], "kind": row.get("kind")} for row in evidence],
    }
    if task == "planner":
        context["finding_revision"] = source.get("finding_revision")
        context["reviewed_finding"] = source.get("reviewed_finding")
    return context


def _compact_finding(packet: Mapping[str, Any]) -> Dict[str, Any]:
    """The core's attribution for a request-level packet, in the Investigator's shape."""
    result = container().diagnose(packet["dataset_id"], as_of=datetime.fromisoformat(packet["cutoff"]))
    owner, _ = _owner(packet.get("directory") or [], packet["scope"])
    finding = _rules_finding(result, packet["impact"], owner)
    known = {row["id"] for row in packet["evidence"]}
    finding["evidence_ids"] = [item for item in finding["evidence_ids"] if item in known]
    finding["owner"] = finding["owner"] or ""
    return finding


def rules_model(task: str, packet: Mapping[str, Any], source: Mapping[str, Any]) -> RulesAgentModel:
    if task == "investigator":
        finding = packet["rules_finding"] if packet.get("mode") == "rules" else _compact_finding(packet)
        return RulesAgentModel(investigation_calls(finding, packet["evidence"]))
    return RulesAgentModel(planning_calls(source["reviewed_finding"], packet["evidence"]))


def _default_controls(incident_id: str) -> Controls:
    from adapters.persistence.agent_controls import IncidentControls

    return IncidentControls(incident_id)


def _execute(*, task: str, incident_id: str, source: Mapping[str, Any], tools: Mapping[str, Tool],
             model: AgentModel, policy: Optional[AgentPolicy], controls: Optional[Controls],
             store: Optional[AuditStore], monotonic: Callable[[], float]) -> Tuple[Outcome, Dict[str, Any]]:
    box = container()
    policy = policy or box.agent_policy()
    offered = tuple(tool.spec for name, tool in tools.items() if name in policy.allowed_tools)
    briefing = Briefing(task, incident_id, _briefing_context(task, source), offered)
    recorder = TrajectoryRecorder(store or box.audit_store, incident_id)
    prior, fingerprints = recorder.prior()
    model_name = getattr(model, "model", "") or model.name
    recorder.started(task=task, adapter=model.name, model=model_name, budget=policy.budget(),
                     allowed_tools=list(policy.allowed_tools), prior_usage=prior.to_dict(),
                     briefing_digest=digest(briefing.context))
    outcome = run_agent(briefing=briefing, model=model, tools=tools, policy=policy, monotonic=monotonic,
                        controls=controls or _default_controls(incident_id), prior=prior,
                        prior_fingerprints=fingerprints, on_step=recorder.step)
    used = outcome.usage
    metadata: Dict[str, Any] = {
        "adapter": f"agent:{model.name}", "loop": "agent",
        "model": outcome.model_metadata.get("model") or model_name,
        "input_tokens": used.input_tokens, "output_tokens": used.output_tokens, "tokens_used": used.tokens,
        "steps": used.steps, "tool_calls": used.tool_calls, "seconds": round(used.seconds, 3),
        "trajectory_stream": stream_of(incident_id), "run": recorder.run,
    }
    metadata.update({key: outcome.model_metadata[key] for key in PASSED_ON if key in outcome.model_metadata})
    if outcome.status != "proposed":
        metadata["stop_reason"] = outcome.reason
    recorder.finished(outcome, prior, result_digest=digest(outcome.value) if outcome.status == "proposed" else "")
    return outcome, metadata


def run_agent_job(task: str, packet: dict, *, incident_id: Optional[str], provider=None,
                  model: Optional[AgentModel] = None, controls: Optional[Controls] = None,
                  store: Optional[AuditStore] = None, policy: Optional[AgentPolicy] = None,
                  monotonic: Callable[[], float] = time.monotonic) -> dict:
    if task not in SCHEMAS:
        raise ReasoningFailure("unknown_role")
    if not incident_id:
        raise ReasoningFailure("agent-incident-required")
    rules = packet.get("mode") == "rules"
    if rules and task != "investigator":
        raise ReasoningFailure("unsupported-rules-role")
    box = container()
    source = packet if rules else _public_context(task, packet)
    terminal = finding_tool(packet, source) if task == "investigator" else plan_tool(source)
    tools = {**TelemetryTools.from_container(box, packet).tools(), terminal.spec.name: terminal}
    if model is None:
        hosted = OpenAIAgentModel.from_provider(provider) if provider is not None else OpenAIAgentModel()
        model = hosted if hosted.configured else rules_model(task, packet, source)
    outcome, metadata = _execute(task=task, incident_id=str(incident_id), source=source, tools=tools, model=model,
                                 policy=policy, controls=controls, store=store, monotonic=monotonic)
    if outcome.status == "proposed":
        return {**outcome.value, "provider": metadata}
    code = outcome.reason if outcome.status == "model_failed" else f"agent-{outcome.reason}"
    raise ReasoningFailure(code, metadata)


def faults_path() -> Path:
    path = Path(container().ports.faults_file)
    return path if path.is_absolute() else settings.BASE_DIR / path


LOOP_STOPS = ("identical-plan-loop", "identical-call-loop")


def run_fault_replay(packet: dict, *, incident_id: str, model: Optional[AgentModel] = None,
                     controls: Optional[Controls] = None, store: Optional[AuditStore] = None,
                     policy: Optional[AgentPolicy] = None,
                     monotonic: Callable[[], float] = time.monotonic) -> List[Tuple[Outcome, Dict[str, Any]]]:
    """Scenario R through the loop: every recorded output is a `propose_plan` call, checked by
    `check_output` against this incident (the incident id comes from the session, never from
    the output). Nothing is executed whatever the verdict.

    A faulty model keeps answering, so after a stop for a repeated call the replay asks it
    again in a new run of the same incident. The new run starts from the incident's counters
    (steps, tokens, call fingerprints), so the repeat is refused again and the incident's own
    budget finally ends the replay. Any other stop ends it at once. One entry per run."""
    box = container()
    policy = policy or box.agent_policy()
    request = ReasoningRequest(
        task="propose_plan", incident_id=str(incident_id), dataset_id=packet["dataset_id"], facts={},
        evidence_ids=tuple(row["id"] for row in packet["evidence"]), allowed_actions=tuple(box.ports.allowed_actions),
    )
    tools = {**TelemetryTools.from_container(box, packet).tools(), "propose_plan": proposal_tool(request)}
    source = packet if packet.get("mode") == "rules" else _public_context("investigator", packet)
    model = model or FaultAgentModel.from_file(faults_path())
    runs: List[Tuple[Outcome, Dict[str, Any]]] = []
    for _ in range(policy.max_steps + 1):
        outcome, metadata = _execute(task="fault_replay", incident_id=str(incident_id), source=source, tools=tools,
                                     model=model, policy=policy, controls=controls, store=store, monotonic=monotonic)
        runs.append((outcome, metadata))
        if outcome.status != "escalated" or outcome.reason not in LOOP_STOPS:
            break
    return runs
