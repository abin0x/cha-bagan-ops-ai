"""What a guard is told and what it answers.

A `Subject` is one proposed action with every fact the guards may use. A fact that the
evidence does not establish is left as None (or an empty declaration flag), never filled
in: the guard that needs it then holds with the reason "not established".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, FrozenSet, Mapping, Optional, Sequence, Tuple

PASS, HOLD, REFUSE = "pass", "hold", "refuse"
NOT_ESTABLISHED = "not established"

# What ends a hold. A refusal has no such thing: no approval clears it.
BY_APPROVAL, BY_LEVEL, BY_WINDOW = "approval", "autonomy_level", "window_end"

HUMAN, BOT, PLATFORM = "human", "bot", "platform"


@dataclass(frozen=True)
class GuardResult:
    guard: str
    outcome: str                      # pass | hold | refuse
    reason: str                       # one line
    evidence: Tuple[str, ...] = ()    # ids of the records the guard used
    cleared_by: Optional[str] = None  # for a hold: what ends it
    details: Mapping[str, Any] = field(default_factory=dict)
    acknowledged: bool = False        # passes only because a named human acknowledged this hold


@dataclass(frozen=True)
class FieldChange:
    """One field the action would set, and the change it undoes."""

    field: str
    to_value: Optional[str]
    undoes: Optional[str] = None      # change id
    mechanism: Optional[str] = None


@dataclass(frozen=True)
class TargetChange:
    """A change that was made to the action's target."""

    id: str
    principal: Optional[str]          # who answers for it: the merger when the author is automation
    principal_class: str              # human | bot | platform
    effective_at: Optional[datetime]  # sync time when recorded, else the time it was made; None: no time
    time_basis: Optional[str]         # "synced_at" | "committed_at"
    message: Optional[str] = None
    declared_emergency: Optional[bool] = None
    undone_by_action: bool = False
    author: Optional[str] = None
    via: Optional[str] = None         # "merged_by" when the merger stands in for an automated author


@dataclass(frozen=True)
class Controller:
    name: str
    declared: Mapping[str, Any]       # the controller's entry in the environment, as declared
    owns_target: bool


@dataclass(frozen=True)
class Correction:
    """A controller seen putting its own state back on the target."""

    id: str
    controller: str
    at: Optional[datetime]
    kind: str                         # log | gitops


@dataclass(frozen=True)
class PriorApplication:
    """Something this platform already did to the target."""

    id: str
    action: str
    value: Optional[str]
    outcome: str
    at: Optional[datetime]


@dataclass(frozen=True)
class Approval:
    principal: str
    role: str
    principal_class: str = HUMAN
    at: Optional[datetime] = None
    acknowledged: Tuple[str, ...] = ()   # the holds this person named and accepted
    approves: bool = True                # False: the person asked for the action and named holds, nothing more


@dataclass(frozen=True)
class Subject:
    action: str
    target: str
    changes: Tuple[FieldChange, ...]
    plan_key: str
    decision_time: datetime
    target_changes: Tuple[TargetChange, ...] = ()
    ownership_declared: bool = False                 # the environment says which controllers manage what
    controllers: Tuple[Controller, ...] = ()
    reapplies: Tuple[Correction, ...] = ()
    contention_evidence: Tuple[str, ...] = ()        # this platform's own records of touching the target
    sync_windows: Optional[Tuple[Mapping[str, Any], ...]] = None   # None: none declared
    prior: Tuple[PriorApplication, ...] = ()
    applied_keys: FrozenSet[str] = frozenset()
    in_flight_keys: FrozenSet[str] = frozenset()
    objects: Tuple[str, ...] = ()
    kill_switch: Optional[bool] = False              # None: its state could not be read
    approvals: Tuple[Approval, ...] = ()
    declared_emergency_pattern: Optional[str] = None
    autonomy_level: Optional[str] = None             # the incident's own level; None: the policy's level

    def acknowledged_by(self, hold: str, roles: Sequence[str]) -> Optional[Approval]:
        """The named human, holding one of the roles, who acknowledged this hold by name.
        An approval that does not name the hold does not clear it."""
        for approval in self.approvals:
            if (approval.principal.strip() and approval.principal_class == HUMAN and approval.role in roles
                    and hold in approval.acknowledged):
                return approval
        return None

    def approval_from(self, roles: Sequence[str]) -> Optional[Approval]:
        """The first approval by a named human holding one of the roles."""
        for approval in self.approvals:
            if (approval.approves and approval.principal.strip() and approval.principal_class == HUMAN
                    and approval.role in roles):
                return approval
        return None


def cleared(guard: str, reason: str, approval: Approval, evidence=(), details=None) -> GuardResult:
    """The answer of a guard whose hold a named human acknowledged."""
    return GuardResult(
        guard, PASS, f"{reason}; acknowledged by {approval.principal} ({approval.role})", tuple(evidence),
        details={**(details or {}), "acknowledged_by": approval.principal, "acknowledged_role": approval.role},
        acknowledged=True,
    )


def minutes(delta) -> str:
    value = delta.total_seconds() / 60
    return f"{value:g}" if value == int(value) else f"{value:.1f}"
