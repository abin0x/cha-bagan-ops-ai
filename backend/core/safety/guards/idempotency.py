from __future__ import annotations

from core.safety.model import PASS, REFUSE, GuardResult, Subject
from core.safety.policy import SafetyPolicy


class Idempotency:
    """This plan was already applied or is in flight, or this platform has already put
    the same value on the target. Either way it is not done a second time."""

    name = "idempotency"

    def __init__(self, policy: SafetyPolicy) -> None:
        self.policy = policy

    def check(self, subject: Subject) -> GuardResult:
        if subject.plan_key in subject.in_flight_keys:
            return GuardResult(self.name, REFUSE, f"plan {subject.plan_key} is in flight: it is not started a second time",
                               details={"plan_key": subject.plan_key})
        if subject.plan_key in subject.applied_keys:
            return GuardResult(self.name, REFUSE, f"plan {subject.plan_key} was already applied: it is not applied again",
                               details={"plan_key": subject.plan_key})
        values = {change.to_value for change in subject.changes if change.to_value is not None}
        repeats = [prior for prior in subject.prior if prior.value is not None and prior.value in values]
        if repeats:
            first = repeats[0]
            when = f" at {first.at.isoformat()}" if first.at is not None else ""
            return GuardResult(
                self.name, REFUSE,
                f"this platform already put {first.value} on {subject.target}{when} ({first.action}); "
                f"the outcome was {first.outcome.replace('_', ' ')}: it is not repeated",
                tuple(prior.id for prior in repeats),
                details={"plan_key": subject.plan_key, "earlier_outcome": first.outcome},
            )
        return GuardResult(self.name, PASS, "no earlier application of this plan is on record",
                           details={"plan_key": subject.plan_key})
