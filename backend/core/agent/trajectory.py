"""What the agent did, step by step. A trajectory is data: it is stored and replayed, and it
never changes an incident by itself."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

ARGUMENT_LIMIT = 8_192


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def bounded_arguments(raw: str, parsed: Any) -> Any:
    """Arguments as stored: the parsed object when it parses and is small, else the text, cut."""
    if parsed is not None and len(canonical(parsed)) <= ARGUMENT_LIMIT:
        return parsed
    return {"unparsed": (raw or "")[:2_000]}


@dataclass(frozen=True)
class GuardrailDecision:
    layer: str      # input | tool | output | policy | budget | control | model
    code: str
    outcome: str    # pass | flag | reject | stop
    detail: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {"layer": self.layer, "code": self.code, "outcome": self.outcome, "detail": self.detail}


@dataclass(frozen=True)
class TrajectoryStep:
    index: int                      # 1-based position in this run
    input_digest: str               # hash chain over the briefing and every earlier result
    reasoning_summary: str          # what the model said it was doing; never used to decide
    tool: Optional[str]
    call_id: str
    arguments: Any
    fingerprint: str                # equal for the same call with the same arguments
    result_digest: str
    result_summary: str
    outcome: str                    # executed | rejected | accepted | stopped | no_call | model_failed
    decisions: Tuple[GuardrailDecision, ...] = ()
    duration_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    extra_calls: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index, "input_digest": self.input_digest, "reasoning_summary": self.reasoning_summary,
            "tool": self.tool, "call_id": self.call_id, "arguments": self.arguments,
            "fingerprint": self.fingerprint, "result_digest": self.result_digest,
            "result_summary": self.result_summary, "outcome": self.outcome,
            "guardrail_decisions": [decision.to_dict() for decision in self.decisions],
            "duration_ms": self.duration_ms,
            "tokens": {"input": self.input_tokens, "output": self.output_tokens, "total": self.tokens},
            "extra_calls": list(self.extra_calls),
        }
