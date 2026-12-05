"""The controlled target opens the pull request with the values of the released plan,
an edited one included, and measures the limits it applies."""
from datetime import datetime, timedelta, timezone

import pytest

from adapters.remediation.local_git import LocalGitRecovery
from core.ports.remediation import RecoveryTargetError
from tests.unit.test_controlled_git import INCIDENT, PATCH


def edited(**values):
    return [{**change, "to_value": values.get(change["field"].rsplit(".", 1)[-1], change["to_value"])}
            for change in PATCH]


def test_an_edited_plan_is_the_pull_request_ci_checks_and_the_controller_applies(tmp_path):
    target = LocalGitRecovery(tmp_path)
    opened = target.open_pull_request(INCIDENT, "release", 1, edited(maxConnections="150"))
    assert "+        maxConnections: 150" in opened["diff"]
    assert "+        http1MaxPendingRequests: 1024" in opened["diff"]
    assert "maxConnections: 200" not in opened["diff"]
    assert target.check_ci(INCIDENT, opened)["status"] == "passed"

    start = datetime(2026, 12, 4, tzinfo=timezone.utc)
    target.merge(INCIDENT, opened)
    target.controller_tick(INCIDENT, start)
    applied = target.observe_applied(INCIDENT)
    assert applied["revision"] == opened["head_sha"] and applied["cause_removed"] is True
    target.controller_tick(INCIDENT, start + timedelta(minutes=1))
    sample, = target.payment_samples(INCIDENT)
    assert (sample["eligible"], sample["failed"]) == (1000, 0)


def test_a_limit_that_keeps_or_lowers_the_faulty_value_does_not_remove_the_cause(tmp_path):
    target = LocalGitRecovery(tmp_path)
    opened = target.open_pull_request(INCIDENT, "release", 1, edited(http1MaxPendingRequests="5"))
    target.merge(INCIDENT, opened)
    target.controller_tick(INCIDENT, datetime(2026, 12, 4, tzinfo=timezone.utc))
    assert target.observe_applied(INCIDENT)["cause_removed"] is False


@pytest.mark.parametrize("value", ["0", "20", "0150", "-5", "1.5", "abc", "100001", " 150", ""])
def test_the_controlled_target_accepts_only_whole_limits_it_can_apply_that_change_the_field(tmp_path, value):
    with pytest.raises(RecoveryTargetError) as caught:
        LocalGitRecovery(tmp_path).validate_patch(edited(maxConnections=value))
    assert caught.value.code == "target-scope"


def test_any_field_other_than_the_value_must_still_be_the_reviewed_one(tmp_path):
    changed = [{**PATCH[0], "base_revision": "f00f00f"}, PATCH[1]]
    with pytest.raises(RecoveryTargetError):
        LocalGitRecovery(tmp_path).validate_patch(changed)
