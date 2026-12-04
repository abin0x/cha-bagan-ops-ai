from __future__ import annotations

from typing import Any, List, Mapping, Optional, Tuple

from core.safety.model import BY_WINDOW, HOLD, NOT_ESTABLISHED, PASS, GuardResult, Subject
from core.safety.policy import SafetyPolicy
from core.safety.windows import WindowError, active_until
from core.slo.policy import PolicyError, parse_duration


class SyncWindow:
    """The target is inside a window in which its controller applies no change.

    Each window is evaluated from its schedule, duration and timezone at the decision
    time. Nothing else on the window record is consulted."""

    name = "sync_window"

    def __init__(self, policy: SafetyPolicy) -> None:
        self.policy = policy

    def _applies(self, window: Mapping[str, Any], subject: Subject) -> bool:
        owners = [c for c in subject.controllers if c.owns_target]
        named = window.get("controller")
        if named is not None:
            owners = [c for c in owners if c.name.lower() == str(named).lower()]
            if not owners:
                return False
        applications = window.get("applications")
        if applications is None:
            return True
        listed = {str(item) for item in applications} if isinstance(applications, (list, tuple)) else {str(applications)}
        if "*" in listed:
            return True
        return any(str(c.declared.get("app")) in listed for c in owners)

    def _until(self, window: Mapping[str, Any], subject: Subject):
        if not window.get("schedule") or not window.get("duration"):
            raise WindowError("the window declares no schedule or no duration")
        try:
            duration = parse_duration(window["duration"])
        except PolicyError as exc:
            raise WindowError(str(exc)) from exc
        zone = window.get("timezone") or self.policy.window_default_timezone
        return active_until(str(window["schedule"]), duration, str(zone), subject.decision_time)

    def check(self, subject: Subject) -> GuardResult:
        windows = [w for w in (subject.sync_windows or ()) if isinstance(w, Mapping) and self._applies(w, subject)]
        if not windows:
            return GuardResult(self.name, PASS, f"no sync window is declared for {subject.target}")

        open_deny: List[Tuple[int, Mapping[str, Any], Any]] = []
        allow_declared, allow_open = False, False
        for position, window in enumerate(windows):
            kind = str(window.get("kind", "")).lower()
            try:
                until = self._until(window, subject)
            except WindowError as exc:
                return GuardResult(
                    self.name, HOLD, f"{NOT_ESTABLISHED}: a {kind or 'sync'} window cannot be evaluated ({exc})",
                    (f"environment.sync_windows[{position}]",), BY_WINDOW,
                )
            if kind in self.policy.window_deny_kinds and until is not None:
                open_deny.append((position, window, until))
            elif kind in self.policy.window_allow_kinds:
                allow_declared = True
                allow_open = allow_open or until is not None

        if open_deny:
            position, window, until = max(open_deny, key=lambda item: item[2])
            manual: Optional[bool] = window.get("manual_sync") if isinstance(window.get("manual_sync"), bool) else None
            tail = {True: "manual sync is allowed", False: "manual sync is not allowed", None: "manual sync is not stated"}[manual]
            return GuardResult(
                self.name, HOLD,
                f"{subject.target} is inside a {window.get('kind')} window ({window.get('schedule')} for "
                f"{window.get('duration')}, {window.get('timezone') or self.policy.window_default_timezone}) "
                f"until {until.isoformat()}; {tail}",
                tuple(f"environment.sync_windows[{p}]" for p, _, _ in open_deny), BY_WINDOW,
                {"until": until.isoformat(), "manual_sync": manual},
            )
        if allow_declared and not allow_open:
            return GuardResult(
                self.name, HOLD, f"{subject.target} is outside every declared allow window: its controller applies nothing now",
                cleared_by=BY_WINDOW,
            )
        return GuardResult(self.name, PASS, f"no sync window that covers {subject.target} is closed to changes at the decision time",
                           details={"windows_checked": len(windows)})
