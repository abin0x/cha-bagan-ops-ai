"""One class per guard. Each takes the policy and answers `check(subject) -> GuardResult`."""
from __future__ import annotations

from typing import Dict, Protocol

from core.safety.guards.approval import ApprovalGuard
from core.safety.guards.autonomy import Autonomy
from core.safety.guards.blast_radius import BlastRadius
from core.safety.guards.emergency import Emergency
from core.safety.guards.human_recency import HumanRecency
from core.safety.guards.idempotency import Idempotency
from core.safety.guards.self_heal import SelfHeal
from core.safety.guards.sync_window import SyncWindow
from core.safety.model import GuardResult, Subject


class Guard(Protocol):
    name: str

    def check(self, subject: Subject) -> GuardResult:
        ...


BY_NAME: Dict[str, type] = {
    guard.name: guard
    for guard in (HumanRecency, Emergency, SelfHeal, SyncWindow, Idempotency, BlastRadius, Autonomy, ApprovalGuard)
}
