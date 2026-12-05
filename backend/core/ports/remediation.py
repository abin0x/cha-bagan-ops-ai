from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Protocol

from core.domain.actions import ActionCommand, ActionResult


PR_BINDING_FIELDS = ("pr_id", "repository", "target", "plan_revision", "base_sha", "head_sha", "diff_digest")


class RecoveryTargetError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class RecoveryTarget(Protocol):
    """A scoped Git pull-request target and independently recorded observations."""

    def validate_patch(self, patch: list[dict]) -> None:
        ...

    def open_pull_request(self, incident_id: str, effect_id: str, plan_revision: int, patch: list[dict]) -> dict:
        ...

    def inspect_pull_request(self, incident_id: str, pr_id: str) -> dict:
        ...

    def lookup_pull_request(self, incident_id: str, effect_id: str) -> dict | None:
        ...

    def check_ci(self, incident_id: str, approved_pr: Mapping[str, Any]) -> dict:
        ...

    def rehearse(self, incident_id: str, pr: Mapping[str, Any], *, merchants=(), retry_storm=False) -> dict:
        ...

    def lookup_merge(self, incident_id: str, approved_pr: Mapping[str, Any]) -> dict | None:
        ...

    def merge(self, incident_id: str, approved_pr: Mapping[str, Any], *, expires_at: datetime | None = None) -> dict:
        ...

    def observe_applied(self, incident_id: str) -> dict | None:
        ...

    def payment_samples(self, incident_id: str) -> list[dict]:
        ...

    def observe_recovery(self, incident_id: str) -> tuple[dict | None, list[dict]]:
        ...


class Remediation(Protocol):
    """Applies an action to the target system. Every write supports dry-run and is idempotent:
    executing the same idempotency key twice changes the world once."""

    def current_state(self, target: str) -> Mapping[str, Any]:
        ...

    def execute(self, command: ActionCommand) -> ActionResult:
        ...

    def undo(self, command: ActionCommand) -> ActionResult:
        """Compensate a previously executed command."""
        ...
