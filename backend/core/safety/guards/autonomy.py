from __future__ import annotations

from typing import Tuple

from core.safety.model import BY_APPROVAL, BY_LEVEL, HOLD, NOT_ESTABLISHED, PASS, REFUSE, GuardResult, Subject
from core.safety.policy import LEVELS, SafetyPolicy

APPROVED_AT = "L2"      # the level at which a person's approval stands in for the next level


def current_level(policy: SafetyPolicy, subject: Subject) -> Tuple[str, str]:
    """The level in force and where it comes from: the kill switch, the incident's own
    level set by a named SRE, or the policy."""
    if subject.kill_switch:
        return policy.kill_switch_level, "kill_switch"
    if subject.autonomy_level in LEVELS:
        return subject.autonomy_level, "incident"
    return policy.level, "policy"


class Autonomy:
    """The level the action needs against the level the incident currently has.
    The kill switch puts every incident at its lowest level whatever was set.

    At L2 an action on the cluster that needs L3 may still run, after a named human
    approves exactly that action and its arguments: that is what L2 means."""

    name = "autonomy"

    def __init__(self, policy: SafetyPolicy) -> None:
        self.policy = policy

    def check(self, subject: Subject) -> GuardResult:
        rule = self.policy.action(subject.action)
        if rule is None:
            return GuardResult(self.name, REFUSE, f"{subject.action} is not an action the policy knows: it has no level")
        if subject.kill_switch is None:
            return GuardResult(
                self.name, HOLD, f"{NOT_ESTABLISHED}: the state of the kill switch could not be read",
                cleared_by=BY_LEVEL, details={"needs": rule.level, "current": None, "kill_switch": None},
            )
        current, source = current_level(self.policy, subject)
        details = {"needs": rule.level, "current": current, "source": source, "kill_switch": bool(subject.kill_switch)}
        if LEVELS.index(rule.level) <= LEVELS.index(current):
            return GuardResult(self.name, PASS, f"{subject.action} needs {rule.level}; the current level is {current}",
                               details=details)
        if (current == APPROVED_AT and rule.path == "direct"
                and LEVELS.index(rule.level) == LEVELS.index(current) + 1):
            approval = subject.approval_from(rule.approval_roles)
            if approval is not None:
                return GuardResult(
                    self.name, PASS,
                    f"{subject.action} needs {rule.level}; at {current} it runs because "
                    f"{approval.principal} ({approval.role}) approved this exact action",
                    details={**details, "approved_by": approval.principal, "role": approval.role},
                )
            return GuardResult(
                self.name, HOLD,
                f"{subject.action} needs {rule.level}; at {current} it runs only after a named human "
                f"with role {' or '.join(rule.approval_roles)} approves this exact action",
                cleared_by=BY_APPROVAL, details={**details, "required_roles": list(rule.approval_roles)},
            )
        if subject.kill_switch:
            reason = f"the kill switch is active: the level is {current}; {subject.action} needs {rule.level}"
        else:
            reason = f"{subject.action} needs {rule.level}; the current level is {current}"
        return GuardResult(self.name, HOLD, reason, cleared_by=BY_LEVEL, details=details)
