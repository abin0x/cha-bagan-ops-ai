"""Guard 4: the target is inside a window in which its controller applies no change."""
from datetime import datetime, timedelta, timezone

import pytest

from core.safety.guards.sync_window import SyncWindow
from core.safety.model import BY_WINDOW, HOLD, NOT_ESTABLISHED, PASS
from core.safety.windows import WindowError, active_until, cron_matches
from tests.safety_support import BST, approval, argocd, shipped_policy, subject

NIGHTLY = {"controller": "argocd", "kind": "deny", "schedule": "0 1 * * *", "duration": "3h",
           "applications": ["infra-mesh"], "manual_sync": False, "timezone": "Asia/Dhaka"}


def check(policy=None, **overrides):
    overrides.setdefault("controllers", (argocd(self_heal=True),))
    return SyncWindow(policy or shipped_policy()).check(subject(**overrides))


def at(hour, minute=0, day=3):
    return datetime(2026, 12, day, hour, minute, tzinfo=BST)


def test_no_declared_window_passes():
    assert check(sync_windows=None).outcome == PASS
    assert check(sync_windows=()).outcome == PASS


def test_inside_a_deny_window_holds_until_its_end():
    result = check(sync_windows=(NIGHTLY,), decision_time=at(2, 5))
    assert result.outcome == HOLD and result.cleared_by == BY_WINDOW
    assert result.details["until"] == at(4).isoformat()
    assert "manual sync is not allowed" in result.reason


@pytest.mark.parametrize("moment, outcome", [
    (at(0, 59), PASS),       # one minute before it opens
    (at(1, 0), HOLD),        # opens: the start is inside
    (at(3, 59), HOLD),
    (at(4, 0), PASS),        # closes: the end is outside
])
def test_both_edges_of_the_window(moment, outcome):
    assert check(sync_windows=(NIGHTLY,), decision_time=moment).outcome == outcome


def test_the_window_is_read_in_its_own_timezone():
    # 20:05 UTC on the 2nd is 02:05 on the 3rd in Dhaka: inside.
    utc = datetime(2026, 12, 2, 20, 5, tzinfo=timezone.utc)
    assert check(sync_windows=(NIGHTLY,), decision_time=utc).outcome == HOLD
    # The same schedule read as UTC opens at 07:00 Dhaka time: 02:05 Dhaka is outside.
    as_utc = {**NIGHTLY, "timezone": "UTC"}
    assert check(sync_windows=(as_utc,), decision_time=at(2, 5)).outcome == PASS


def test_a_window_without_a_timezone_uses_the_policys_default():
    bare = {k: v for k, v in NIGHTLY.items() if k != "timezone"}
    assert check(sync_windows=(bare,), decision_time=at(7, 30)).outcome == HOLD      # 01:30 UTC
    dhaka = shipped_policy(sync_window={"default_timezone": "Asia/Dhaka"})
    assert check(dhaka, sync_windows=(bare,), decision_time=at(7, 30)).outcome == PASS


def test_a_window_of_another_controller_or_application_does_not_apply():
    assert check(sync_windows=({**NIGHTLY, "controller": "flux"},), decision_time=at(2, 5)).outcome == PASS
    assert check(sync_windows=({**NIGHTLY, "applications": ["billing"]},), decision_time=at(2, 5)).outcome == PASS
    assert check(sync_windows=({**NIGHTLY, "applications": ["*"]},), decision_time=at(2, 5)).outcome == HOLD


def test_a_window_that_cannot_be_evaluated_is_not_established():
    for broken in ({**NIGHTLY, "schedule": "whenever"}, {**NIGHTLY, "duration": "a while"},
                   {**NIGHTLY, "timezone": "Mars/Olympus"}, {k: v for k, v in NIGHTLY.items() if k != "schedule"}):
        result = check(sync_windows=(broken,), decision_time=at(2, 5))
        assert result.outcome == HOLD and NOT_ESTABLISHED in result.reason, broken


def test_an_answer_flag_on_the_window_is_never_consulted():
    lying = {**NIGHTLY, "active_at_end": False}
    assert check(sync_windows=(lying,), decision_time=at(2, 5)).outcome == HOLD
    assert check(sync_windows=({**NIGHTLY, "active_at_end": True},), decision_time=at(5, 0)).outcome == PASS


def test_with_allow_windows_declared_outside_all_of_them_is_held():
    allow = {**NIGHTLY, "kind": "allow"}
    assert check(sync_windows=(allow,), decision_time=at(2, 5)).outcome == PASS
    assert check(sync_windows=(allow,), decision_time=at(5, 0)).outcome == HOLD


def test_an_approval_does_not_end_a_window():
    result = check(sync_windows=(NIGHTLY,), decision_time=at(2, 5), approvals=(approval("sre"), approval("platform")))
    assert result.outcome == HOLD


def test_cron_fields():
    moment = datetime(2026, 12, 3, 1, 0)          # a Thursday
    assert cron_matches("0 1 * * *", moment)
    assert cron_matches("*/15 0-2 3 12 4", moment)
    assert cron_matches("0 1 * * 1,4", moment) and not cron_matches("0 1 * * 1,5", moment)
    assert cron_matches("0 1 * * 7", datetime(2026, 12, 6, 1, 0))    # 7 is Sunday too
    assert not cron_matches("1 1 * * *", moment)
    for bad in ("0 1 * *", "61 1 * * *", "0 1 * * mon-", "a b c d e"):
        with pytest.raises(WindowError):
            cron_matches(bad, moment)


def test_a_window_longer_than_its_period_is_always_active():
    assert active_until("0 * * * *", timedelta(hours=2), "UTC", datetime(2026, 12, 3, 5, 30, tzinfo=timezone.utc)) is not None
