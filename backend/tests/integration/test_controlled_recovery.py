"""Drive the reviewed Case A plan through actual Git, a separate controller and named H3."""
from datetime import datetime, timedelta, timezone
import json

import pytest
from django.conf import settings
from django.core.management import call_command

from adapters.persistence.models import ControlledRecovery, HandoffIncident
from adapters.persistence.recovery import POLL_INTERVAL
from adapters.remediation.local_git import LocalGitRecovery, MAIN, RETRY_CHANGE_ID, RETRY_PATH, _git, _resolve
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
    assert reviewed["state"] == "PLANNING", reviewed["jobs"]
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


def test_failed_merchant_recovery_reopens_and_requires_new_git_approval(target, advance_clock, provider_wire, monkeypatch):
    from adapters.persistence.event_store import PostgresAuditStore
    from adapters.persistence.handoff import _digest
    from adapters.reasoning import openai
    from core.lifecycle.phases import replay

    monkeypatch.setattr(settings, "CONTROLLED_VERIFICATION_MERCHANT", "demo-shop")
    monkeypatch.setattr(settings, "CONTROLLED_PROBE_RETRY_STORM", True)
    sre, platform = signed_in("shift-lead", "sre"), signed_in("change-lead", "platform")
    incident_id, url, first_pr = release_proposal(sre, platform)
    old = sre.get(url).json()
    assert command(platform, url + "/approvals", "h2-first", **h2_body(first_pr)).status_code == 202
    call_command("run_worker", once=True)
    call_command("run_recovery_controller", once=True)
    advance_clock(timedelta(minutes=1))
    call_command("run_recovery_controller", once=True)
    call_command("run_worker", once=True)
    reopened = sre.get(url).json()
    first_effect = old["recovery"]["effect_id"]
    assert reopened["state"] == "INVESTIGATING" and reopened["evidence_digest"] != old["evidence_digest"]
    assert reopened["review"] is None and reopened["proposal"] is None
    assert reopened["recovery"]["failed_recovery"]["effect_id"] == first_effect
    scopes = reopened["recovery"]["verification"]["scopes"]
    assert [(s["kind"], s["name"], s["eligible"], s["failed"], s["status"]) for s in scopes] == [
        ("service", "payments-api", 1000, 1, "holding"), ("merchant", "demo-shop", 100, 1, "unhealthy")]
    assert [event["type"] for event in reopened["history"]].count("investigation_reopened") == 1
    lifecycle, phase = replay(incident_id, PostgresAuditStore().load(incident_id))
    assert phase == "INVESTIGATING" and lifecycle.failed_verifications == 1
    assert lifecycle.history[-1].trigger == "reinvestigate"
    assert command(sre, url + "/closure", "no-close", verification_digest="a" * 64).status_code == 409
    assert not set(CHANGES) & {row["id"] for row in reopened["evidence"]}
    assert RETRY_CHANGE_ID in {row["id"] for row in reopened["evidence"]}
    assert b"demo-shop" in sre.get("/operator/" + incident_id).content

    stages = []

    def response(payload, _api_key):
        wire = json.loads(payload["input"])
        stage = wire["routing_stage"]
        stages.append(stage)
        assert wire["failed_recovery"]["effect_id"] == first_effect
        citations = ["impact:post-apply", "metric:retry-attempts", RETRY_CHANGE_ID]
        if stage == "luna":
            answer = {"status": "needs_evidence", "change_ids": [], "evidence_ids": ["impact:post-apply"],
                      "summary": "The merchant remains unhealthy.", "alternative": "", "owner": "",
                      "missing_evidence": "Check observed retries after the ledger fix."}
        elif stage == "sol":
            answer = {"status": "finding", "summary": "The retry policy is still active.", "owner": "TEAM-PAYMENTS",
                      "evidence_ids": citations, "change_ids": [RETRY_CHANGE_ID], "alternative": "Caller overflow was zero.",
                      "missing_evidence": ""}
        else:
            answer = {"status": "proposal", "action": "propose_revert", "summary": "Restore the observed retry rule.",
                      "target": "payments-api", "evidence_ids": citations, "change_ids": [RETRY_CHANGE_ID],
                      "expected_signal": "The merchant failure count falls.", "verification": "Check both scopes.",
                      "rollback": "Hold on a new failure.", "missing_evidence": ""}
        return {"id": "resp_" + stage, "status": "completed", "model": payload["model"], "usage": {
            "input_tokens": 40, "output_tokens": 48}, "output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps(answer)}]}]}

    monkeypatch.setattr(openai, "request_response", response)
    for _ in range(3):
        call_command("run_worker", once=True)
    proposed = sre.get(url).json()
    assert stages == ["luna", "sol", "planner"] and proposed["state"] == "PROPOSED", proposed["jobs"]
    row = HandoffIncident.objects.get(pk=incident_id)
    original_proposal = row.proposal
    row.proposal = dict(original_proposal, patch=list(reversed(old["proposal"]["patch"])))
    row.save(update_fields=["proposal"])
    repeated = command(platform, url + "/actions", "repeat", plan_revision=row.finding_revision,
                       plan_digest=_digest(row.proposal))
    assert repeated.status_code == 409 and repeated.json()["error"] == "ineffective-action"
    row.proposal = original_proposal
    row.save(update_fields=["proposal"])
    holds = [hold["guard"] for hold in platform.get(url).json()["release_safety"]["clearable"]]
    assert {"human_recency", "emergency", "self_heal"} == set(holds)
    held = command(platform, url + "/actions", "second-effect", plan_revision=row.finding_revision,
                   plan_digest=proposed["proposal_digest"])
    assert held.status_code == 409 and set(held.json()["clearable_holds"]) == set(holds)
    released = command(platform, url + "/actions", "second-effect", plan_revision=row.finding_revision,
                       plan_digest=proposed["proposal_digest"], acknowledged_holds=holds)
    assert released.status_code == 202 and released.json()["recovery"]["effect_id"] != first_effect
    call_command("run_worker", once=True)
    second_pr = platform.get(url).json()["recovery"]["pr"]
    assert second_pr["path"] == RETRY_PATH and second_pr["base_sha"] == first_pr["head_sha"]
    assert command(platform, url + "/approvals", "stale-grant", **h2_body(first_pr)).status_code == 409
    assert command(platform, url + "/approvals", "h2-second", **h2_body(second_pr)).status_code == 202
    call_command("run_worker", once=True)
    call_command("run_recovery_controller", once=True)
    for _ in range(5):
        advance_clock(timedelta(minutes=1))
        call_command("run_recovery_controller", once=True)
        call_command("run_worker", once=True)
    verified = sre.get(url).json()
    assert verified["state"] == "AWAITING_H3", verified["recovery"]
    assert verified["recovery"]["prior_failures"][0]["effect_id"] == first_effect
    assert all(s["status"] == "verified" for s in verified["recovery"]["verification"]["scopes"])
    proof = {"verification_digest": verified["recovery"]["verification"]["digest"]}
    assert command(sre, url + "/verification", "ack-second", **proof).status_code == 202
    assert command(sre, url + "/closure", "close-second", **proof).json()["state"] == "CLOSED"
    lifecycle, phase = replay(incident_id, PostgresAuditStore().load(incident_id))
    assert phase == "CLOSED" and lifecycle.failed_verifications == 1


def test_healthy_service_opens_one_linked_case_for_a_policy_qualified_merchant(monkeypatch):
    from django.db import transaction
    from adapters.persistence import handoff
    from adapters.persistence.merchant_incidents import open_merchant_investigations

    sre = signed_in("merchant-duty", "sre")
    policy = {"objective": 0.99, "min_eligible": 10, "min_coverage": 0.8}
    monkeypatch.setattr(settings, "MERCHANT_SLO_POLICIES", {"payments-api": {"M-1007": policy}})
    admitted = command(sre, "/incidents", "merchant-J", dataset_id="advanced/scenario-J")
    parent_id = admitted.json()["id"]
    assert handoff.process_one(incident_id=parent_id)
    parent = sre.get("/incidents/" + parent_id).json()
    assert parent["state"] == "NO_INCIDENT" and parent["merchant_impact"][0]["policy_status"] == "breached"
    [link] = parent["merchant_investigations"]
    child_id = link["incident_id"]
    with transaction.atomic():
        open_merchant_investigations(HandoffIncident.objects.select_for_update().get(pk=parent_id))
    assert HandoffIncident.objects.count() == 2
    assert handoff.process_one(incident_id=child_id)
    child = sre.get("/incidents/" + child_id).json()
    assert child["linked_parent"] == parent_id and child["investigation_scope"]["merchant"] == "M-1007"
    assert child["state"] == "NEEDS_REVIEW" and child["impact"]["failed"] == child["impact"]["eligible"] == 13
    assert child["proposal"] is None and all(r["kind"] in ("impact", "metric") for r in child["evidence"])
    assert all(r["labels"]["merchant"] == "M-1007" for r in child["evidence"] if r["kind"] == "metric")
    with pytest.raises(handoff.HandoffError) as denied:
        handoff.detail(child_id, services=["other-service"])
    assert denied.value.code == "not-found"

    # A stricter policy is pinned on the next run; it cannot reclassify the previous run.
    monkeypatch.setattr(settings, "MERCHANT_SLO_POLICIES", {"payments-api": {"M-1007": {**policy, "min_eligible": 100}}})
    sparse = command(sre, "/incidents", "sparse-J", dataset_id="advanced/scenario-J").json()["id"]
    assert handoff.process_one(incident_id=sparse)
    observed = sre.get("/incidents/" + sparse).json()
    assert observed["merchant_impact"][0]["policy_status"] == "insufficient-evidence"
    assert not observed["merchant_investigations"]
