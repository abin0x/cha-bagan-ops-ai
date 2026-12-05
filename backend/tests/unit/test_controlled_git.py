from datetime import datetime, timedelta, timezone

import pytest

from adapters.remediation.local_git import MAIN, LocalGitRecovery, _git, _pull_ref
from core.ports.remediation import RecoveryTargetError


INCIDENT = "controlled-test"
PATCH = [
    {
        "change_id": change_id, "target": "ledger-service", "field": f"trafficPolicy.connectionPool.{field}",
        "from_value": before, "to_value": after, "base_revision": "a41f9c2", "repository": "infra/mesh",
        "path": "destinationrules/ledger-service.yaml", "object_kind": "DestinationRule",
    }
    for change_id, field, before, after in (
        ("CFG-014", "tcp.maxConnections", "20", "200"),
        ("CFG-014b", "http.http1MaxPendingRequests", "10", "1024"),
    )
]


def test_real_git_merge_retries_original_receipt(tmp_path):
    target = LocalGitRecovery(tmp_path)
    opened = target.open_pull_request(INCIDENT, "release", 1, PATCH)
    assert "+        maxConnections: 200" in opened["diff"]
    assert "+        http1MaxPendingRequests: 1024" in opened["diff"]
    assert target.open_pull_request(INCIDENT, "release", 1, PATCH) == opened
    assert target.check_ci(INCIDENT, opened)["status"] == "passed"
    expired = datetime(2025, 1, 1, tzinfo=timezone.utc)
    with pytest.raises(RecoveryTargetError) as error:
        target.merge(INCIDENT, opened, expires_at=expired)
    assert error.value.code == "approval-expired"
    assert target.lookup_merge(INCIDENT, opened) is None

    merged = target.merge(INCIDENT, opened)
    assert merged == {"revision": opened["head_sha"], "replayed": False}
    restarted = LocalGitRecovery(tmp_path)
    assert restarted.inspect_pull_request(INCIDENT, opened["pr_id"]) == opened
    assert restarted.lookup_merge(INCIDENT, opened) == {**merged, "replayed": True}
    assert restarted.merge(INCIDENT, opened, expires_at=expired) == {**merged, "replayed": True}


def test_base_drift_fences_an_approved_pull_request(tmp_path):
    target = LocalGitRecovery(tmp_path)
    opened = target.open_pull_request(INCIDENT, "release", 1, PATCH)
    repo = target._repository(INCIDENT)
    base = opened["base_sha"]
    new_base = _git(repo, "commit-tree", f"{base}^{{tree}}", "-p", base, "-m", "Main advanced").decode().strip()
    _git(repo, "update-ref", MAIN, new_base, base)
    drifted = target.inspect_pull_request(INCIDENT, opened["pr_id"])
    assert drifted["base_sha"] == new_base
    assert drifted["diff_digest"] == opened["diff_digest"]
    with pytest.raises(RecoveryTargetError, match="fresh H2"):
        target.merge(INCIDENT, opened)
    assert target.check_ci(INCIDENT, drifted)["checks"]["reviewed_parent"] is False
    assert target.lookup_merge(INCIDENT, opened) is None


def test_ci_fails_when_an_exactly_reviewed_head_has_the_wrong_patch(tmp_path):
    target = LocalGitRecovery(tmp_path)
    approved = target.open_pull_request(INCIDENT, "release", 1, PATCH)
    repo = target._repository(INCIDENT)
    base, head = approved["base_sha"], approved["head_sha"]
    message = _git(repo, "show", "-s", "--format=%B", head)
    bad_head = _git(repo, "commit-tree", f"{base}^{{tree}}", "-p", base, "-F", "-", data=message).decode().strip()
    _git(repo, "update-ref", _pull_ref(approved["pr_id"], "head"), bad_head, head)
    with pytest.raises(RecoveryTargetError, match="fresh H2"):
        target.check_ci(INCIDENT, approved)
    refreshed = target.inspect_pull_request(INCIDENT, approved["pr_id"])
    ci = target.check_ci(INCIDENT, refreshed)
    assert ci["status"] == "failed" and not ci["checks"]["reviewed_ledger_limits"]
    with pytest.raises(RecoveryTargetError, match="CI checks"):
        target.merge(INCIDENT, refreshed)


def test_controller_measures_applied_config_without_backfilling_gaps(tmp_path):
    target = LocalGitRecovery(tmp_path)
    pull = target.open_pull_request(INCIDENT, "release", 1, PATCH)
    start = datetime(2026, 12, 4, tzinfo=timezone.utc)
    assert target.observe_applied(INCIDENT) is None
    target.controller_tick(INCIDENT, start)
    assert target.observe_applied(INCIDENT) == {
        "application_id": 1, "revision": pull["base_sha"], "observed_at": start.isoformat(), "cause_removed": False,
    }
    synced = start + timedelta(minutes=1)
    target.controller_tick(INCIDENT, synced)
    baseline, = target.payment_samples(INCIDENT)
    assert (baseline["eligible"], baseline["failed"], baseline["overflow"]) == (1000, 700, 700)

    target.merge(INCIDENT, pull)
    assert target.observe_applied(INCIDENT)["revision"] == pull["base_sha"]
    target.controller_tick(INCIDENT, synced)
    assert target.observe_applied(INCIDENT) == {
        "application_id": 2, "revision": pull["head_sha"], "observed_at": synced.isoformat(), "cause_removed": True,
    }
    assert target.payment_samples(INCIDENT) == []
    target.controller_tick(INCIDENT, synced + timedelta(minutes=1))
    target.controller_tick(INCIDENT, synced + timedelta(minutes=3))
    target.controller_tick(INCIDENT, synced + timedelta(minutes=3))
    samples = target.payment_samples(INCIDENT)
    assert len(samples) == 2
    assert samples[0]["window_end"] < samples[1]["window_start"]
    assert {(sample["revision"], sample["scope"], sample["eligible"], sample["failed"], sample["overflow"])
            for sample in samples} == {(pull["head_sha"], "payments-api", 1000, 0, 0)}


def test_rehearsal_reads_both_immutable_trees_without_applying(tmp_path):
    from adapters.remediation.local_git import RETRY_CHANGE_ID, _resolve, _retry_patch

    target = LocalGitRecovery(tmp_path)
    first = target.open_pull_request(INCIDENT, "first", 1, PATCH)
    preview = target.rehearse(INCIDENT, first, merchants=["shop"])
    assert preview["verdict"] == "better" and preview["diff_digest"] == first["diff_digest"]
    assert preview["scopes"][0]["before_failed"] == 700 and preview["scopes"][0]["after_failed"] == 0
    assert target.observe_applied(INCIDENT) is None and _resolve(target._repository(INCIDENT), MAIN) == first["base_sha"]
    target.merge(INCIDENT, first)
    applied = {"revision": first["head_sha"], "observed_at": "2026-12-05T00:00:00+00:00"}
    change = target.retry_change(INCIDENT, applied)
    assert change["id"] == RETRY_CHANGE_ID
    second = target.open_pull_request(INCIDENT, "next", 2, [_retry_patch(change["commit_sha"])])
    tied = target.rehearse(INCIDENT, second, merchants=["shop"])
    residual = target.rehearse(INCIDENT, second, merchants=["shop"], retry_storm=True)
    assert tied["verdict"] == "tie" and all(row["verdict"] == "tie" for row in tied["scopes"])
    assert residual["verdict"] == "better" and residual["scopes"][1]["before_failed"] == 1
    assert residual["scopes"][1]["after_failed"] == 0 and _resolve(target._repository(INCIDENT), MAIN) == first["head_sha"]
