from __future__ import annotations

from core.safety.model import BY_LEVEL, HOLD, NOT_ESTABLISHED, PASS, REFUSE, GuardResult, Subject
from core.safety.policy import LEVELS, SafetyPolicy


class Autonomy:
    """The level the action needs against the level the platform currently has.
    The kill switch puts the platform at its lowest level whatever the policy says."""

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
        current = self.policy.kill_switch_level if subject.kill_switch else self.policy.level
        details = {"needs": rule.level, "current": current, "kill_switch": bool(subject.kill_switch)}
        if LEVELS.index(rule.level) <= LEVELS.index(current):
            return GuardResult(self.name, PASS, f"{subject.action} needs {rule.level}; the current level is {current}",
                               details=details)
        if subject.kill_switch:
            reason = f"the kill switch is active: the level is {current}; {subject.action} needs {rule.level}"
        else:
            reason = f"{subject.action} needs {rule.level}; the current level is {current}"
        return GuardResult(self.name, HOLD, reason, cleared_by=BY_LEVEL, details=details)
