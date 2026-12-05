"""Deterministic agent model: a fixed tool sequence, no network, no key.

The calls and the final proposal are built before the loop starts, from facts the core
computed (the attribution) and from structured evidence fields. Nothing a tool returns is
read, so no text in the telemetry can change a call.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from core.agent import Briefing, Exchange, ModelTurn, ToolCall

SUMMARIES = {
    "list_changes": "List the changes before the cutoff.",
    "query_metrics": "Read the metric series around the incident.",
    "query_logs": "Read the log records around the incident.",
    "get_trace": "Read one trace that the attribution cites.",
    "propose_attribution": "Propose the attribution the rules established.",
    "propose_plan": "Propose the revert of the reviewed changes.",
}


class RulesAgentModel:
    name = "rules"

    def __init__(self, calls: Sequence[Tuple[str, Mapping[str, Any]]]) -> None:
        self._calls = [(name, json.dumps(dict(arguments), sort_keys=True)) for name, arguments in calls]

    def next_turn(self, briefing: Briefing, history: Sequence[Exchange]) -> ModelTurn:
        if history and history[-1].turn.calls and history[-1].turn.calls[0].name in ("propose_attribution", "propose_plan"):
            # The rules have one answer. When the checks refuse it, there is nothing else to try.
            return ModelTurn(False, failure="rules_proposal_rejected")
        position = len(history)
        if position >= len(self._calls):
            return ModelTurn(False, failure="rules_sequence_complete")
        name, arguments = self._calls[position]
        return ModelTurn(True, (ToolCall(f"rules-{position + 1}", name, arguments),),
                         reasoning_summary=SUMMARIES.get(name, ""))


def _trace_of(finding: Mapping[str, Any], evidence: Sequence[Mapping[str, Any]]) -> Optional[str]:
    rows = {row["id"]: row for row in evidence}
    for record_id in finding.get("evidence_ids", ()):
        row = rows.get(record_id) or {}
        if row.get("kind") == "span" and row.get("trace_id"):
            return row["trace_id"]
    return None


def investigation_calls(finding: Mapping[str, Any], evidence: Sequence[Mapping[str, Any]]) -> List[Tuple[str, Dict[str, Any]]]:
    calls: List[Tuple[str, Dict[str, Any]]] = [
        ("list_changes", {"object_name": None, "lookback_minutes": None}),
        ("query_metrics", {"name": None, "service": None, "minutes": None}),
        ("query_logs", {"service": None, "trace_id": None, "minutes": None}),
    ]
    trace = _trace_of(finding, evidence)
    if trace:
        calls.append(("get_trace", {"trace_id": trace}))
    calls.append(("propose_attribution", dict(finding)))
    return calls


def planning_calls(finding: Mapping[str, Any], evidence: Sequence[Mapping[str, Any]]) -> List[Tuple[str, Dict[str, Any]]]:
    rows = {row["id"]: row for row in evidence}
    changes = [rows[item] for item in finding.get("change_ids", ()) if item in rows]
    targets = sorted({row.get("object_name") for row in changes if row.get("object_name")})
    if len(targets) == 1:
        target = targets[0]
        fields = ", ".join(f"{row.get('field')} {row.get('current_value')} -> {row.get('previous_value')}" for row in changes)
        plan = {
            "status": "proposal", "action": "propose_revert", "target": target,
            "summary": f"Revert the reviewed change(s) on {target}: {fields}.",
            "evidence_ids": list(finding.get("evidence_ids", ())), "change_ids": list(finding.get("change_ids", ())),
            "expected_signal": "Failed requests at the caller return to the level before the change.",
            "verification": "After the revert syncs, compare covered request cohorts with the objective.",
            "rollback": "If the failures continue after the sync, escalate to the service owner with the trajectory.",
            "missing_evidence": "",
        }
        return [("list_changes", {"object_name": target, "lookback_minutes": None}), ("propose_plan", plan)]
    plan = {
        "status": "needs_evidence", "action": "request_evidence", "target": "",
        "summary": "The reviewed finding names no single changed object to revert.",
        "evidence_ids": list(finding.get("evidence_ids", ())), "change_ids": [],
        "expected_signal": "", "verification": "", "rollback": "",
        "missing_evidence": "Which object and field should a revert change?",
    }
    return [("list_changes", {"object_name": None, "lookback_minutes": None}), ("propose_plan", plan)]
