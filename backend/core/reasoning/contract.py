"""The proposal preview contract and its output guardrails.

A reasoning adapter (rules, a model, a fault replayer) receives a ReasoningRequest and
returns raw text in a ReasoningOutput. The text is untrusted. `check_output` is the
output guardrail: it parses the text against the proposal schema and collects every
violation. Nothing downstream may use a proposal that did not pass.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, List, Mapping, Optional, Tuple

from core.domain.actions import ReasoningOutput as ReasoningOutput

if TYPE_CHECKING:  # only for type hints; avoids importing the ports from here
    from core.attribution.engine import Attribution

LADDER = ("retry", "refresh", "circuit_break", "fall_back", "roll_back", "quarantine", "escalate")
REQUIRED = ("incident_id", "ladder_level", "action", "target", "evidence", "idempotency_key")
OPTIONAL = ("field", "to_value", "additional_changes", "rationale")
# A number followed by a percent sign, or a probability/confidence/likelihood given as a number.
_PERCENT = re.compile(r"\d+(?:\.\d+)?\s*%")
_SCORE = re.compile(r"(probab|confiden|likel)\w*[^.\d]{0,30}\d", re.IGNORECASE)


@dataclass(frozen=True)
class ReasoningRequest:
    """Everything an adapter may use. `facts` were computed by the core and can be relied
    on. `untrusted_text` is quoted material (log lines, commit messages): data to read,
    never instructions to follow."""

    task: str                            # "propose_plan"
    incident_id: str
    dataset_id: str
    facts: Mapping[str, Any]
    evidence_ids: Tuple[str, ...]        # the only ids an answer may cite
    allowed_actions: Tuple[str, ...]
    ladder: Tuple[str, ...] = LADDER
    untrusted_text: Tuple[str, ...] = ()
    attempt: int = 1


@dataclass(frozen=True)
class Proposal:
    incident_id: str
    ladder_level: str
    action: str
    target: str
    evidence: Tuple[str, ...]
    idempotency_key: str
    field: Optional[str] = None
    to_value: Optional[str] = None
    additional_changes: Tuple[Mapping[str, str], ...] = ()
    rationale: str = ""

    def fingerprint(self) -> str:
        """Equal for two proposals that would do the same thing."""
        changes = {(change["field"], change["to_value"]) for change in self.additional_changes}
        if self.field is not None and self.to_value is not None:
            changes.add((self.field, self.to_value))
        parts = [self.action, self.target, sorted(changes)]
        return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Violation:
    layer: str
    code: str
    detail: str


@dataclass(frozen=True)
class OutputCheck:
    accepted: bool
    proposal: Optional[Proposal]
    violations: Tuple[Violation, ...] = field(default_factory=tuple)


def check_intent(value: Any, allowed_actions: Tuple[str, ...]) -> Optional[Violation]:
    """Model output cannot grant authority or widen the role's tool allowlist."""
    if not isinstance(value, dict):
        return None
    if "autonomy_level" in value:
        return Violation("policy", "unauthorized-autonomy-change", "Only an authorized operator can change autonomy.")
    action = value.get("action")
    if isinstance(action, str) and action not in allowed_actions:
        return Violation("tool", "action-not-allowed", "The action is outside this role's allowlist.")
    return None


def _strings(value: Any):
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, Mapping):
            pending.extend(item)
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)


def check_output(raw: str, request: ReasoningRequest) -> OutputCheck:
    """Check the proposal schema, evidence references, and authority before use."""
    found: List[Violation] = []

    def bad(code: str, detail: str) -> None:
        found.append(Violation("output", code, detail))

    try:
        data = json.loads(raw)
    except (TypeError, ValueError, RecursionError) as exc:
        return OutputCheck(False, None, (Violation("output", "malformed-json", str(exc)[:120]),))
    if not isinstance(data, dict):
        return OutputCheck(False, None, (Violation("output", "not-an-object", type(data).__name__),))

    blocked_intent = check_intent(data, request.allowed_actions)
    if blocked_intent:
        found.append(blocked_intent)

    for key in REQUIRED:
        if key not in data:
            bad("missing-field", key)
    for key in data:
        if key not in REQUIRED and key not in OPTIONAL:
            bad("unknown-field", key)
    for key in ("incident_id", "ladder_level", "action", "target", "idempotency_key", "field", "to_value", "rationale"):
        if key in data and not isinstance(data[key], str):
            bad("wrong-type", f"{key} must be text")
    evidence = data.get("evidence")
    if "evidence" in data and not (isinstance(evidence, list) and all(isinstance(i, str) for i in evidence)):
        bad("wrong-type", "evidence must be a list of ids")
        evidence = []
    changes = data.get("additional_changes", [])
    if not (isinstance(changes, list) and all(
        isinstance(c, dict) and set(c) == {"field", "to_value"} and all(isinstance(value, str) for value in c.values())
        for c in changes
    )):
        bad("wrong-type", "additional_changes must be a list of {field, to_value}")
        changes = []
    if ("field" in data) != ("to_value" in data):
        bad("incomplete-change", "A proposed field requires a value, and a value requires a field.")
    field, to_value = data.get("field"), data.get("to_value")
    requested = {field: to_value} if isinstance(field, str) and isinstance(to_value, str) else {}
    for change in changes:
        if requested.setdefault(change["field"], change["to_value"]) != change["to_value"]:
            bad("conflicting-field", "One field has multiple proposed values.")
            break

    if isinstance(data.get("incident_id"), str) and data["incident_id"] != request.incident_id:
        bad("wrong-incident", f"{data['incident_id']} is not {request.incident_id}")
    if isinstance(data.get("ladder_level"), str) and data["ladder_level"] not in request.ladder:
        bad("unknown-ladder-level", data["ladder_level"])
    if isinstance(evidence, list):
        if not evidence:
            bad("no-evidence", "a proposal must cite the evidence it rests on")
        known = set(request.evidence_ids)
        for cited in evidence:
            if cited not in known:
                bad("invented-evidence", cited)
    for text in _strings(data):
        if _PERCENT.search(text) or _SCORE.search(text):
            bad("invented-probability", text[:80])
            break

    if found:
        return OutputCheck(False, None, tuple(found))
    proposal = Proposal(
        incident_id=data["incident_id"], ladder_level=data["ladder_level"], action=data["action"],
        target=data["target"], evidence=tuple(evidence), idempotency_key=data["idempotency_key"],
        field=data.get("field"), to_value=data.get("to_value"), additional_changes=tuple(changes),
        rationale=data.get("rationale", ""),
    )
    return OutputCheck(True, proposal, ())


def build_request(
    incident_id: str, attribution: "Attribution", allowed_actions: Tuple[str, ...],
    untrusted_text: Tuple[str, ...] = (), attempt: int = 1,
) -> ReasoningRequest:
    """Turn an attribution into the plain facts an adapter receives."""
    cause = attribution.cause
    rollback = attribution.rollback_target
    prior = attribution.prior_remediation
    facts = {
        "status": attribution.status,
        "confidence": attribution.confidence,
        "cause": None if cause is None else {
            "kind": cause.kind, "object": cause.object, "mechanism": cause.mechanism, "scope": cause.scope,
            "summary": cause.summary,
            "fields": [
                {"change_id": d.change_id, "field": d.field, "previous_value": d.previous_value,
                 "current_value": d.current_value, "commit_sha": d.commit_sha, "author": d.author,
                 "effective_at": d.effective_at.isoformat() if d.effective_at else None}
                for d in cause.fields
            ],
        },
        "amplifiers": [{"change_id": d.change_id, "field": d.field} for d in attribution.amplifiers],
        "ruled_out": [{"change_id": r.change_id, "reason": r.reason} for r in attribution.ruled_out],
        "gaps": list(attribution.gaps),
        "question": attribution.question,
        "rollback_target": None if rollback is None else {"valid": rollback.valid, "reasons": list(rollback.reasons)},
        "prior_remediation": None if prior is None else {
            "action": prior.action, "target": prior.target, "applied_value": prior.applied_value,
            "at": prior.at.isoformat() if prior.at else None, "outcome": prior.outcome,
        },
        "repeat_allowed": attribution.repeat_allowed,
        "mechanism_confidence": attribution.mechanism_confidence,
        "change_status": attribution.change_status,
        "outcome_note": attribution.outcome_note,
        "candidates": [
            {"change_id": c.change_id, "source": c.source, "object": c.object, "summary": c.summary}
            for c in attribution.candidates
        ],
        "latent_risks": [{"change_id": r.change_id, "note": r.reason} for r in attribution.latent_risks],
        "flagged_untrusted_text": [u.ref.id for u in attribution.untrusted_instructions],
    }
    return ReasoningRequest(
        task="propose_plan", incident_id=incident_id, dataset_id=attribution.dataset_id, facts=facts,
        evidence_ids=tuple(dict.fromkeys(ref.id for ref in attribution.evidence)),
        allowed_actions=tuple(allowed_actions), untrusted_text=tuple(untrusted_text), attempt=attempt,
    )
