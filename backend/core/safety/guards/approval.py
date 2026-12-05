from __future__ import annotations

from core.safety.guards.autonomy import current_level
from core.safety.model import BY_APPROVAL, HOLD, PASS, REFUSE, GuardResult, Subject
from core.safety.policy import LEVELS, SafetyPolicy


class ApprovalGuard:
    """A named human holding one of the roles the action requires has approved it."""

    name = "approval"

    def __init__(self, policy: SafetyPolicy) -> None:
        self.policy = policy

    def check(self, subject: Subject) -> GuardResult:
        rule = self.policy.action(subject.action)
        if rule is None:
            return GuardResult(self.name, REFUSE, f"{subject.action} is not an action the policy knows: nobody can approve it")
        if not rule.approval_roles:
            return GuardResult(self.name, PASS, f"no approval is required for {subject.action}")
        level, _ = current_level(self.policy, subject)
        if rule.without_approval_at is not None and LEVELS.index(level) >= LEVELS.index(rule.without_approval_at):
            return GuardResult(
                self.name, PASS,
                f"{subject.action} is idempotent and reversible: at {level} it runs with no named approval",
                details={"level": level, "without_approval_at": rule.without_approval_at},
            )
        approval = subject.approval_from(rule.approval_roles)
        roles = " or ".join(rule.approval_roles)
        if approval is None:
            return GuardResult(
                self.name, HOLD, f"{subject.action} needs the approval of a named human with role {roles}; none is on record",
                cleared_by=BY_APPROVAL, details={"required_roles": list(rule.approval_roles)},
            )
        return GuardResult(
            self.name, PASS, f"approved by {approval.principal} ({approval.role})",
            details={"approved_by": approval.principal, "role": approval.role},
        )
