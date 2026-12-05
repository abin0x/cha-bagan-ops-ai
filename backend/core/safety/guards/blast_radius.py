from __future__ import annotations

from core.safety.model import HOLD, NOT_ESTABLISHED, PASS, REFUSE, GuardResult, Subject
from core.safety.policy import SafetyPolicy


class BlastRadius:
    """The action touches more objects or fields than the policy allows for one action."""

    name = "blast_radius"

    def __init__(self, policy: SafetyPolicy) -> None:
        self.max_objects = policy.max_objects
        self.max_fields = policy.max_fields

    def check(self, subject: Subject) -> GuardResult:
        objects = {name.lower() for name in subject.objects} or {subject.target.lower()}
        fields = [change for change in subject.changes]
        details = {"objects": len(objects), "fields": len(fields),
                   "max_objects": self.max_objects, "max_fields": self.max_fields}
        evidence = tuple(change.undoes for change in fields if change.undoes)
        if not fields or any(not str(change.field or "").strip() for change in fields):
            return GuardResult(
                self.name, HOLD, f"{NOT_ESTABLISHED}: the action does not name every field it would set, so its scope is unknown",
                evidence, details=details,
            )
        if len(objects) > self.max_objects:
            return GuardResult(
                self.name, REFUSE, f"the action touches {len(objects)} objects; one action may touch {self.max_objects}",
                evidence, details=details,
            )
        if len(fields) > self.max_fields:
            return GuardResult(
                self.name, REFUSE, f"the action sets {len(fields)} fields; one action may set {self.max_fields}",
                evidence, details=details,
            )
        return GuardResult(
            self.name, PASS,
            f"the action sets {len(fields)} field(s) on {len(objects)} object(s), inside the allowed scope "
            f"({self.max_fields} fields, {self.max_objects} object(s))",
            evidence, details=details,
        )
