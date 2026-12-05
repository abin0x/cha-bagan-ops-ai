"""Drive the reviewed Case A plan through actual Git, a separate controller and named H3."""
from datetime import datetime, timedelta, timezone

import pytest
from django.conf import settings
from django.core.management import call_command

from adapters.persistence.models import ControlledRecovery
from adapters.persistence.recovery import POLL_INTERVAL
from adapters.remediation.local_git import LocalGitRecovery, MAIN, _git, _resolve
from core.ports.remediation import PR_BINDING_FIELDS
from tests.integration.test_investigator_handoff import (
    CHANGES, assert_live_response, command, paid_openai, provider_wire, signed_in, start,
)


pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]


@pytest.fixture
def target(tmp_path, monkeypatch):
    root = tmp_path / "target"
    monkeypatch.setattr(settings, "CONTROLLED_RECOVERY_ROOT", root)
    return LocalGitRecovery(root)


@pytest.fixture
def advance_clock(monkeypatch):
    now = datetime.now(timezone.utc) + timedelta(minutes=1)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)

    def advance(interval):
        nonlocal now
        now += interval

    return advance


def release_proposal(sre, platform):
    incident = start(sre)
    url = "/incidents/" + incident["id"]
    call_command("run_worker", once=True)
    reviewed = sre.get(url).json()
    assert reviewed["state"] == "AWAITING_REVIEW", reviewed["jobs"]
    assert command(sre, url + "/attribution", "h1", decision="confirm", finding_revision=reviewed["finding_revision"],
                   evidence_digest=reviewed["evidence_digest"]).status_code == 202
    call_command("run_worker", once=True)
    proposed = platform.get(url).json()
    assert proposed["state"] == "PROPOSED", proposed["jobs"]
    release = {"plan_revision": proposed["finding_revision"], "plan_digest": proposed["proposal_digest"],
               "acknowledged_holds": [hold["guard"] for hold in proposed["release_safety"]["clearable"]]}
    assert command(sre, url + "/actions", "not-platform", **release).status_code == 403
    response = command(platform, url + "/actions", "release", **release)
    assert response.status_code == 202, response.content
    assert response.json()["state"] == "PREPARING_PR"
    call_command("run_worker", once=True)
    opened = platform.get(url).json()
    assert opened["state"] == "AWAITING_H2", opened["recovery"]
    assert command(platform, url + "/actions", "release", **release).json()["recovery"]["effect_id"] == (
        opened["recovery"]["effect_id"]
    )
    return incident["id"], url, opened["recovery"]["pr"]


def h2_body(pr):
    return {**{k: pr[k] for k in PR_BINDING_FIELDS}, "decision": "approve", "stage": "merge"}


def exercise_controlled_recovery(target, advance_clock):
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    incident, url, pr = release_proposal(sre, platform)
    assert pr["base_sha"] != pr["head_sha"] and len(pr["diff_digest"]) == 64
    assert "http1MaxPendingRequests" in pr["diff"] and "maxConnections" in pr["diff"]
    repo = target._repository(incident)
    assert _resolve(repo, MAIN) == pr["base_sha"]

    call_command("run_recovery_controller", once=True)
    advance_clock(timedelta(minutes=1))
    call_command("run_recovery_controller", once=True)
    baseline, = target.payment_samples(incident)
    assert baseline["revision"] == pr["base_sha"] and baseline["eligible"] == 1000 and baseline["failed"] == 700
    args = h2_body(pr)
    assert command(sre, url + "/approvals", "sre-h2", **args).status_code == 403
    assert command(platform, url + "/approvals", "stale", **{**args, "diff_digest": "0" * 64}).status_code == 409
    call_command("run_worker", once=True)
    assert _resolve(repo, MAIN) == pr["base_sha"]
    h2 = command(platform, url + "/approvals", "h2", **args)
    assert h2.status_code == 202, h2.content
    assert h2.json()["recovery"]["grant"]["actor"] == "platform-engineer"
    call_command("run_worker", once=True)
    merged = sre.get(url).json()
    assert merged["state"] == "AWAITING_APPLY"
    assert merged["recovery"]["ci"]["status"] == "passed"
    assert merged["recovery"]["merge"]["revision"] == _resolve(repo, MAIN) == pr["head_sha"]
    assert target.observe_applied(incident)["revision"] == pr["base_sha"]
    assert command(sre, url + "/closure", "h3", verification_digest="0" * 64,
                   outcome="verified", budget={"post_failed": 0}).json()["error"] == "verification-missing"

    advance_clock(POLL_INTERVAL)
    call_command("run_worker", once=True)
    assert sre.get(url).json()["state"] == "AWAITING_APPLY"
    call_command("run_recovery_controller", once=True)
    advance_clock(POLL_INTERVAL)
    call_command("run_worker", once=True)
    observed = sre.get(url).json()
    assert observed["state"] == "VERIFYING" and observed["recovery"]["applied"]["revision"] == pr["head_sha"]
    assert observed["recovery"]["applied"]["cause_removed"] is True

    def measure(minutes, streak):
        advance_clock(timedelta(minutes=minutes))
        call_command("run_recovery_controller", once=True)
        call_command("run_worker", once=True)
        snapshot = sre.get(url).json()
        assert snapshot["recovery"]["verification"]["consecutive_healthy"] == streak
        return snapshot

    assert measure(1, 1)["state"] == "VERIFYING"
    assert measure(2, 1)["state"] == "VERIFYING"
    for streak in range(2, 6):
        verified = measure(1, streak)
    assert verified["state"] == "AWAITING_H3"
    result = verified["recovery"]["verification"]
    assert result["budget"]["original_failed"] == 4260 and result["budget"]["original_eligible"] == 30000
    assert result["budget"]["post_failed"] == 0 and result["budget"]["post_eligible"] == 5000
    assert all(sample["scope"] == "payments-api" and sample["revision"] == pr["head_sha"] for sample in result["proof"])
    resolution = {"verification_digest": result["digest"]}
    assert command(platform, url + "/closure", "h3", **resolution).status_code == 403
    assert command(sre, url + "/closure", "h3", **resolution).json()["error"] == "verification-missing"
    assert command(sre, url + "/verification", "ack", **resolution).status_code == 202
    closed = command(sre, url + "/closure", "h3", **resolution)
    assert closed.status_code == 202, closed.content
    assert closed.json()["state"] == "CLOSED"
    assert closed.json()["recovery"]["closure"]["actor"] == "on-call-sre"
    assert closed.json()["recovery"]["closure"]["applied_revision"] == pr["head_sha"]
    history = closed.json()["history"]
    assert [e["actor"] for e in history if e["type"] in ("h2_merge_approved", "h3_closed")] == [
        "platform-engineer", "on-call-sre",
    ]
    assert command(sre, url + "/closure", "h3", **resolution).json()["receipt"]["replayed"]
    assert sre.get(url).json()["history"] == history
    return closed.json()


def test_controlled_recovery_waits_for_exact_h2_application_and_measured_h3(target, advance_clock, provider_wire):
    exercise_controlled_recovery(target, advance_clock)
    assert len(provider_wire) == 2


@pytest.mark.live_openai
@paid_openai
def test_controlled_recovery_with_hosted_openai(target, advance_clock):
    closed = exercise_controlled_recovery(target, advance_clock)
    finding, proposal = closed["finding"], closed["proposal"]
    assert assert_live_response(finding) != assert_live_response(proposal)
    assert set(finding["change_ids"]) == {change["change_id"] for change in proposal["patch"]} == set(CHANGES)
    assert proposal["review"] == closed["review"]
    assert proposal["finding_revision"] == closed["review"]["finding_revision"]
    assert proposal["evidence_digest"] == closed["evidence_digest"]


def test_worker_invalidates_h2_when_actual_base_changes(target, advance_clock, provider_wire):
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    incident, url, pr = release_proposal(sre, platform)
    assert command(platform, url + "/approvals", "h2", **h2_body(pr)).status_code == 202
    repo = target._repository(incident)
    base = pr["base_sha"]
    tree = _git(repo, "rev-parse", f"{base}^{{tree}}").decode().strip()
    changed = _git(repo, "commit-tree", tree, "-p", base, "-m", "Advance controlled main").decode().strip()
    _git(repo, "update-ref", MAIN, changed, base)
    call_command("run_worker", once=True)
    refreshed = platform.get(url).json()
    assert refreshed["state"] == "AWAITING_H2"
    assert refreshed["recovery"]["pr"]["base_sha"] == changed
    assert refreshed["recovery"]["grant"]["status"] == "invalidated"
    assert command(platform, url + "/approvals", "old", **h2_body(pr)).status_code == 409
    assert command(platform, url + "/approvals", "new", **h2_body(refreshed["recovery"]["pr"])).status_code == 202
    call_command("run_worker", once=True)
    held = platform.get(url).json()
    assert held["recovery"]["ci"]["status"] == "failed"
    assert _resolve(repo, MAIN) == changed and "merge" not in held["recovery"]
    assert ControlledRecovery.objects.count() == 1
