from __future__ import annotations

from typing import Optional

from core.safety.model import (
    BY_APPROVAL, HOLD, NOT_ESTABLISHED, PASS, REFUSE, Controller, GuardResult, Subject, cleared,
)
from core.safety.policy import SafetyPolicy


class SelfHeal:
    """Another controller manages the target.

    Refused when that controller is seen putting its own state back on the target, or
    when it self-heals and the action would change the cluster directly. An action that
    goes through Git is applied by the controller itself, so its ownership is no conflict."""

    name = "self_heal"

    def __init__(self, policy: SafetyPolicy) -> None:
        self.policy = policy

    def _self_heals(self, controller: Controller) -> Optional[bool]:
        """True, False, or None when the declaration cannot be read."""
        rule = self.policy.controllers.get(controller.name.lower())
        if rule is None:
            return self.policy.unknown_controller_self_heals
        if rule.self_heals == "always":
            return True
        if rule.self_heals == "never":
            return False
        value = controller.declared.get(rule.key, rule.default)
        return value if isinstance(value, bool) else None

    def check(self, subject: Subject) -> GuardResult:
        if not subject.ownership_declared:
            reason = f"{NOT_ESTABLISHED}: the environment does not say which controller manages {subject.target}"
            approval = subject.acknowledged_by(self.name, self.policy.ownership_cleared_by)
            if approval is not None:
                return cleared(self.name, reason, approval)
            return GuardResult(self.name, HOLD, reason, cleared_by=BY_APPROVAL)

        owners = [c for c in subject.controllers if c.owns_target]
        if not owners:
            return GuardResult(self.name, PASS, f"no declared controller manages {subject.target}")
        names = ", ".join(c.name for c in owners)

        seen = [c for c in subject.reapplies if c.controller.lower() in {o.name.lower() for o in owners}]
        if seen:
            return GuardResult(
                self.name, REFUSE,
                f"{seen[0].controller} is putting its own state back on {subject.target}: "
                f"a change made now would be contended",
                tuple(c.id for c in seen) + tuple(subject.contention_evidence),
                details={"controller": seen[0].controller, "reapplies": len(seen)},
            )

        rule = self.policy.action(subject.action)
        direct = rule is None or rule.path == "direct"
        healing = {c.name: self._self_heals(c) for c in owners}
        unreadable = [name for name, value in healing.items() if value is None]
        if unreadable:
            reason = (f"{NOT_ESTABLISHED}: whether {unreadable[0]} self-heals {subject.target} "
                      f"cannot be read from its declaration")
            approval = subject.acknowledged_by(self.name, self.policy.ownership_cleared_by)
            if approval is not None:
                return cleared(self.name, reason, approval, details={"controller": unreadable[0]})
            return GuardResult(self.name, HOLD, reason, cleared_by=BY_APPROVAL, details={"controller": unreadable[0]})
        healers = [c for c in owners if healing[c.name]]
        if healers and direct:
            within = healers[0].declared.get("revert_within_seconds")
            tail = f" within {within} s" if isinstance(within, (int, float)) and not isinstance(within, bool) else ""
            return GuardResult(
                self.name, REFUSE,
                f"{healers[0].name} self-heals {subject.target}: a direct change would be reverted{tail}",
                details={"controller": healers[0].name},
            )
        if healers:
            return GuardResult(
                self.name, PASS,
                f"{healers[0].name} self-heals {subject.target}; the action goes through Git, which it applies itself",
                details={"controller": healers[0].name},
            )
        return GuardResult(self.name, PASS, f"{names} manages {subject.target} with self-heal off",
                           details={"controller": owners[0].name})
