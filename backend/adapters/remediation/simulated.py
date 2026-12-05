"""Remediation adapter with no cluster behind it.

It keeps the state of each route it was asked to change and the result under each
idempotency key it applied, so the same key twice changes the state once. A dry run
reports what would change and changes nothing. Every result says it is simulated.
"""
from __future__ import annotations

import threading
from typing import Any, Dict, Mapping, Tuple

from core.domain.actions import ActionCommand, ActionResult

SIMULATED = "simulated"

# action -> (field, value it sets, value its undo puts back)
ACTIONS: Mapping[str, Tuple[str, str, str]] = {
    "circuit_break_single_route": ("circuit_breaker", "open", "closed"),
}


class MemoryRouteStore:
    """For tests and the contract suite: one process, no database."""

    def __init__(self) -> None:
        self._rows: Dict[str, Tuple[dict, dict]] = {}
        self._lock = threading.Lock()

    def load(self, target: str) -> Tuple[dict, dict]:
        with self._lock:
            state, applied = self._rows.get(target, ({}, {}))
            return dict(state), dict(applied)

    def save(self, target: str, state: dict, applied: dict) -> None:
        with self._lock:
            self._rows[target] = (dict(state), dict(applied))


class DatabaseRouteStore:
    """Shared by both API instances and the worker. Callers hold a transaction."""

    def load(self, target: str) -> Tuple[dict, dict]:
        from adapters.persistence.models import SimulatedRoute

        row = SimulatedRoute.objects.select_for_update().filter(target=target).first()
        return (dict(row.state), dict(row.applied)) if row else ({}, {})

    def save(self, target: str, state: dict, applied: dict) -> None:
        from adapters.persistence.models import SimulatedRoute

        SimulatedRoute.objects.update_or_create(target=target, defaults={"state": state, "applied": applied})


class SimulatedRouteControl:
    """The Remediation port over a simulated cluster."""

    name = SIMULATED

    def __init__(self, store) -> None:
        self.store = store

    def _view(self, target: str, state: Mapping[str, Any]) -> Dict[str, Any]:
        return {"target": target, "circuit_breaker": state.get("circuit_breaker", "closed"), "simulated": True}

    def current_state(self, target: str) -> Mapping[str, Any]:
        state, _ = self.store.load(target)
        return self._view(target, state)

    def _apply(self, command: ActionCommand, value_index: int, key: str) -> ActionResult:
        if command.action not in ACTIONS:
            raise ValueError(f"the simulated cluster has no action {command.action!r}")
        field = ACTIONS[command.action][0]
        value = ACTIONS[command.action][value_index]
        state, applied = self.store.load(command.target)
        before = self._view(command.target, state)
        after = {**before, field: value}
        if command.dry_run:
            return ActionResult(False, False, before, after, "simulated dry run: nothing was changed")
        if key in applied:
            kept = applied[key]
            return ActionResult(False, True, kept["before"], kept["after"],
                                "simulated: this key was already applied; nothing was changed again")
        applied[key] = {"before": before, "after": after}
        self.store.save(command.target, {**state, field: value}, applied)
        return ActionResult(True, False, before, after, f"simulated: {field} set to {value} on {command.target}")

    def execute(self, command: ActionCommand) -> ActionResult:
        return self._apply(command, 1, command.idempotency_key)

    def undo(self, command: ActionCommand) -> ActionResult:
        return self._apply(command, 2, f"undo:{command.idempotency_key}")
