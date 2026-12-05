from __future__ import annotations

import re
from typing import List, Optional

from core.safety.model import BY_APPROVAL, HOLD, NOT_ESTABLISHED, PASS, GuardResult, Subject, cleared
from core.safety.policy import SafetyPolicy

QUOTE_LIMIT = 40
PATTERN_LIMIT = 200


class Emergency:
    """A change the action would undo was declared an emergency: its commit message
    matches the declaration pattern, or the change record carries the declaration."""

    name = "emergency"

    def __init__(self, policy: SafetyPolicy) -> None:
        self.pattern = policy.emergency_pattern
        self.roles = policy.emergency_cleared_by

    def _patterns(self, subject: Subject) -> List["re.Pattern[str]"]:
        found = [re.compile(self.pattern)]
        declared = subject.declared_emergency_pattern
        # A pattern declared by the environment is data: it is used only if it is a
        # pattern at all, and never replaces the policy's own.
        if isinstance(declared, str) and declared and declared != self.pattern and len(declared) <= PATTERN_LIMIT:
            try:
                found.append(re.compile(declared))
            except re.error:
                pass
        return found

    def _declaration(self, message: Optional[str], patterns) -> Optional[str]:
        if not isinstance(message, str):
            return None
        for pattern in patterns:
            match = pattern.search(message)
            if match:
                return match.group(0)[:QUOTE_LIMIT]
        return None

    def check(self, subject: Subject) -> GuardResult:
        # A revert is judged by the changes it would undo. An action that undoes no change
        # (a circuit-break on a route) is judged by the changes made to its target.
        reverting = any(change.undoes for change in subject.changes)
        undone = [c for c in subject.target_changes if c.undone_by_action] if reverting else list(subject.target_changes)
        patterns = self._patterns(subject)
        declared, unknown = [], []
        for change in undone:
            quoted = self._declaration(change.message, patterns)
            if quoted is not None:
                declared.append((change, f"its message opens with {quoted!r}"))
            elif change.declared_emergency is True:
                declared.append((change, "its change record declares an emergency"))
            elif change.message is None and change.declared_emergency is None:
                unknown.append(change)
        if declared:
            change, how = declared[0]
            reason = f"{change.id} by {change.principal} is a declared emergency change: {how}"
            evidence = tuple(c.id for c, _ in declared)
            details = {"principal": change.principal, "declaration": how}
        elif unknown or not undone:
            what = f"{unknown[0].id} has no commit message or declaration to check" if unknown \
                else "the change the action would undo is not on record" if reverting \
                else f"no change to {subject.target} is on record"
            reason, evidence, details = f"{NOT_ESTABLISHED}: {what}", tuple(c.id for c in unknown), {}
        else:
            what = "no change the action would undo" if reverting else f"no change made to {subject.target}"
            return GuardResult(self.name, PASS, f"{what} is a declared emergency", tuple(c.id for c in undone))
        approval = subject.acknowledged_by(self.name, self.roles)
        if approval is not None:
            return cleared(self.name, reason, approval, evidence, details)
        return GuardResult(self.name, HOLD, reason, evidence, BY_APPROVAL, details)
