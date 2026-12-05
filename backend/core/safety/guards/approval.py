from __future__ import annotations

from core.safety.model import BY_APPROVAL, HOLD, PASS, REFUSE, GuardResult, Subject
from core.safety.policy import SafetyPolicy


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
