"""Data for remediation, notification and the hosted incident reasoning roles."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional


@dataclass(frozen=True)
class ActionCommand:
    """One remediation step. The idempotency key identifies the intended effect."""

    action: str
    target: str
    idempotency_key: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    dry_run: bool = False

    def __post_init__(self) -> None:
        if not self.idempotency_key:
            raise ValueError("every action needs an idempotency key")


@dataclass(frozen=True)
class ActionResult:
    applied: bool
    replayed: bool
    before: Optional[Mapping[str, Any]]
    after: Optional[Mapping[str, Any]]
    detail: str = ""


@dataclass(frozen=True)
class ReasoningRequest:
    task: str
    context: Mapping[str, Any]


@dataclass(frozen=True)
class ReasoningOutput:
    """Untrusted raw text or a provider failure, with optional usage metadata."""

    adapter: str
    available: bool
    raw: str
    tokens_used: int = 0
    failure: str = ""
    model: str = ""
    response_id: str = ""
    request_id: str = ""
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    requested_service_tier: Optional[str] = None
    service_tier: Optional[str] = None
    retry_after_seconds: Optional[int] = None
    usage_status: str = "unknown"
    cached_input_tokens: Optional[int] = None


@dataclass(frozen=True)
class Notice:
    kind: str
    subject: str
    body: str
    data: Mapping[str, Any] = field(default_factory=dict)
