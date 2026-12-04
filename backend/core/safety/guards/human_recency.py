from __future__ import annotations

from core.safety.model import BY_APPROVAL, HOLD, HUMAN, NOT_ESTABLISHED, PASS, GuardResult, Subject, minutes
from core.safety.policy import SafetyPolicy


class HumanRecency:
    """A human changed the target within the window before the decision time.

    Age runs from the change's sync time when recorded, else from the time it was made.
    Whether a change exactly on the window's edge counts is the policy's choice."""

    name = "human_recency"

    def __init__(self, policy: SafetyPolicy) -> None:
        self.window = policy.recency_window
        self.edge_is_recent = policy.recency_at_exactly_window == "hold"
        self.roles = policy.recency_cleared_by

    def _held(self, subject: Subject, reason: str, evidence, details) -> GuardResult:
        approval = subject.approval_from(self.roles)
        if approval is not None:
            return GuardResult(
                self.name, PASS, f"{reason}; accepted by {approval.principal} ({approval.role})", evidence,
                details={**details, "accepted_by": approval.principal},
            )
        return GuardResult(self.name, HOLD, reason, evidence, BY_APPROVAL, details)

    def check(self, subject: Subject) -> GuardResult:
        span = minutes(self.window)
        if not subject.target_changes:
            return self._held(
                subject, f"{NOT_ESTABLISHED}: no change to {subject.target} is on record, so who last changed it is unknown",
                (), {},
            )
        people = [c for c in subject.target_changes if c.principal_class == HUMAN]
        recent = []
        for change in people:
            if change.effective_at is None:
                continue
            age = subject.decision_time - change.effective_at
            if age < self.window or (self.edge_is_recent and age == self.window):
                recent.append((age, change))
        if recent:
            age, change = min(recent, key=lambda pair: pair[0])
            basis = change.time_basis or "committed_at"
            return self._held(
                subject,
                f"{change.principal} changed {subject.target} {minutes(age)} minutes before the decision "
                f"({basis}), inside the {span}-minute window",
                tuple(c.id for _, c in sorted(recent, key=lambda pair: pair[0])),
                {"principal": change.principal, "age_minutes": age.total_seconds() / 60, "age_from": basis,
                 "window_minutes": self.window.total_seconds() / 60, "via": change.via},
            )
        untimed = [c for c in people if c.effective_at is None]
        if untimed:
            return self._held(
                subject,
                f"{NOT_ESTABLISHED}: {untimed[0].id} by {untimed[0].principal} carries no time, so its age is unknown",
                tuple(c.id for c in untimed), {"principal": untimed[0].principal},
            )
        if not people:
            return GuardResult(
                self.name, PASS, f"no human change to {subject.target} is on record; the changes are by automation",
                tuple(c.id for c in subject.target_changes),
            )
        latest = max(people, key=lambda c: c.effective_at)
        age = subject.decision_time - latest.effective_at
        return GuardResult(
            self.name, PASS,
            f"the latest human change to {subject.target} ({latest.principal}) is {minutes(age)} minutes old, "
            f"not inside the {span}-minute window",
            (latest.id,),
            details={"principal": latest.principal, "age_minutes": age.total_seconds() / 60,
                     "age_from": latest.time_basis, "window_minutes": self.window.total_seconds() / 60},
        )
