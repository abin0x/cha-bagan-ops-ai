"""Deterministic Reasoning adapter. No model, no network.

It keeps the workflow usable when no model is configured or the model is down. It reads
only `request.facts` (computed by the core); it never reads the untrusted text.
"""
from __future__ import annotations

import hashlib
import json

from core.reasoning.contract import ReasoningOutput, ReasoningRequest

REVERT = "open_revert_pr"
ESCALATE = "escalate"


def _key(*parts: str) -> str:
    return "plan-" + hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


class RulesReasoning:
    name = "rules"

    def propose(self, request: ReasoningRequest) -> ReasoningOutput:
        try:
            return ReasoningOutput(self.name, True, json.dumps(self._plan(request), sort_keys=True))
        except Exception as exc:  # the port never raises: say why instead
            return ReasoningOutput(self.name, False, "", failure=f"{type(exc).__name__}: {exc}")

    def _plan(self, request: ReasoningRequest) -> dict:
        facts = request.facts or {}
        cause = facts.get("cause") or {}
        fields = cause.get("fields") or []
        rollback = facts.get("rollback_target") or {}
        evidence = list(request.evidence_ids)
        if not evidence:
            raise ValueError("no evidence to rest a proposal on")

        reason = None
        if facts.get("status") != "ATTRIBUTED":
            reason = f"attribution is {facts.get('status')}: a human must review before any change"
        elif not facts.get("repeat_allowed", True):
            reason = "an earlier remediation did not recover the service; it is not repeated"
        elif cause.get("kind") != "configuration" or not fields:
            reason = f"the cause is a {cause.get('kind')}: there is no configuration change to revert"
        elif not rollback.get("valid", False):
            reason = "the previous values are not a valid rollback target: " + "; ".join(rollback.get("reasons") or [])
        elif REVERT not in request.allowed_actions:
            reason = f"{REVERT} is not an allowed action"

        target = cause.get("object") or "unknown"
        if reason is not None:
            return {
                "incident_id": request.incident_id, "ladder_level": "escalate", "action": ESCALATE,
                "target": target, "evidence": evidence, "rationale": reason,
                "idempotency_key": _key(request.incident_id, ESCALATE, target),
            }
        first, rest = fields[0], fields[1:]
        plan = {
            "incident_id": request.incident_id, "ladder_level": "roll_back", "action": REVERT, "target": target,
            "field": first["field"], "to_value": first["previous_value"], "evidence": evidence,
            "rationale": f"revert {len(fields)} field(s) of commit {first.get('commit_sha')} to the previous value",
            "idempotency_key": _key(request.incident_id, REVERT, target,
                                    *[f"{f['field']}={f['previous_value']}" for f in fields]),
        }
        if rest:
            plan["additional_changes"] = [{"field": f["field"], "to_value": f["previous_value"]} for f in rest]
        return plan
