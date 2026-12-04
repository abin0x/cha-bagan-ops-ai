from __future__ import annotations

from typing import Any, Mapping, Protocol

from core.domain.actions import ActionCommand, ActionResult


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
