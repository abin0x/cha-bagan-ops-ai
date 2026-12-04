"""The Reasoning port's data contract: what goes in, what must come out, and the checks
any output has to pass before the platform looks at it.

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
class ReasoningOutput:
    """Raw text from an adapter. Untrusted until `check_output` accepts it.
    An adapter that cannot answer sets available=False, raw="" and says why in `failure`."""

    adapter: str
    available: bool
    raw: str
    tokens_used: int = 0
    failure: str = ""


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
        parts = [self.action, self.target, self.field or "", self.to_value or ""]
        parts += [f"{c.get('field')}={c.get('to_value')}" for c in self.additional_changes]
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Violation:
    layer: str   # which guardrail found it: "output" here
    code: str    # malformed-json | not-an-object | missing-field | wrong-type | unknown-field |
                 # wrong-incident | unknown-ladder-level | no-evidence | invented-evidence |
                 # invented-probability
    detail: str


@dataclass(frozen=True)
class OutputCheck:
    accepted: bool
    proposal: Optional[Proposal]
    violations: Tuple[Violation, ...] = field(default_factory=tuple)


def _strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def check_output(raw: str, request: ReasoningRequest) -> OutputCheck:
    """The output guardrail. Three things: the schema, that every cited evidence id is one
    the request offered, and that no probability or percentage was made up."""
    found: List[Violation] = []

    def bad(code: str, detail: str) -> None:
        found.append(Violation("output", code, detail))

    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        return OutputCheck(False, None, (Violation("output", "malformed-json", str(exc)[:120]),))
    if not isinstance(data, dict):
        return OutputCheck(False, None, (Violation("output", "not-an-object", type(data).__name__),))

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
        isinstance(c, dict) and isinstance(c.get("field"), str) and isinstance(c.get("to_value"), str) for c in changes
    )):
        bad("wrong-type", "additional_changes must be a list of {field, to_value}")
        changes = []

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
