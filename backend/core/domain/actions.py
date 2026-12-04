"""Commands sent through the Remediation and Notification ports, and their results.
The Reasoning port has its own records in core/reasoning/contract.py."""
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
class Notice:
    kind: str
    subject: str
    body: str
    data: Mapping[str, Any] = field(default_factory=dict)
