"""Chain of Responsibility over the guards.

Every guard is asked and its answer recorded, also after an earlier one has held or
refused: the record then shows everything that stands in the way, not only the first
thing. The first guard in the policy's order that does not pass decides."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from core.safety.guards import BY_NAME
from core.safety.model import PASS, GuardResult, Subject
from core.safety.policy import SafetyPolicy

ROLLBACK_TARGET = "rollback_target"   # the check made before the chain

# The code a command gets when this guard stands in its way.
ERROR_CODES = {
    "approval": "approval-missing",
    "human_recency": "recent-human-change",
    "emergency": "emergency-change",
    "self_heal": "controller-conflict",
    "sync_window": "sync-window",
    "idempotency": "already-applied",
    "blast_radius": "blast-radius",
    "autonomy": "autonomy-level",
    ROLLBACK_TARGET: "invalid-rollback-target",
}


def error_code(guard: str) -> str:
    return ERROR_CODES[guard]


@dataclass(frozen=True)
class ChainResult:
    results: Tuple[GuardResult, ...]
    deciding: Optional[GuardResult]

    @property
    def deciding_guard(self) -> Optional[str]:
        return self.deciding.guard if self.deciding else None

    @property
    def outcome(self) -> str:
        return self.deciding.outcome if self.deciding else PASS


class SafetyChain:
    def __init__(self, policy: SafetyPolicy) -> None:
        self.guards = tuple(BY_NAME[name](policy) for name in policy.order)

    def run(self, subject: Subject) -> ChainResult:
        results = tuple(guard.check(subject) for guard in self.guards)
        deciding = next((result for result in results if result.outcome != PASS), None)
        return ChainResult(results, deciding)
