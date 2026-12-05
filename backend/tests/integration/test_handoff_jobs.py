"""Replay, fencing and scheduling at the persisted handoff boundary."""
from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.utils import timezone

from adapters.persistence import handoff
from adapters.persistence.models import ControlledRecovery, HandoffIncident, ReasoningJob
from adapters.reasoning.openai import OpenAIReasoning
from adapters.reasoning.workflow import ReasoningFailure


pytestmark = [pytest.mark.db, pytest.mark.django_db]


@pytest.fixture
def pending(monkeypatch):
    row = handoff.start("corrected/scenario-A", actor="on-call", idempotency_key="run")
    change = next(item for item in row["evidence"] if item["id"] == "CFG-014")
    log = next(item for item in row["evidence"] if item["kind"] == "log")
    packet = HandoffIncident.objects.get(pk=row["id"]).packet
    owner = next(item["owner"] for item in packet["directory"] if item["service"] == row["scope"])
    finding = {
        "status": "finding", "summary": "Caller-side failures after an applied limit change.",
        "owner": owner, "alternative": "A separate upstream failure.",
        "evidence_ids": ["impact:eligible-payments", change["id"], log["id"], "MET-A3"],
        "change_ids": [change["id"]], "missing_evidence": "",
    }
    monkeypatch.setattr(handoff, "propose", lambda *args, **kwargs: {
        **finding, "provider": {"adapter": "fixture", "tokens_used": 120},
    })
    assert handoff.process_one(incident_id=row["id"])
    return handoff.detail(row["id"])


def confirm(row, **changes):
    arguments = {
        "actor": "service-owner", "role": "owner", "services": [row["scope"]],
        "decision": "confirm", "finding_revision": row["finding_revision"],
        "evidence_digest": row["evidence_digest"], "idempotency_key": "review",
    }
    arguments.update(changes)
    return handoff.review(row["id"], **arguments)


def test_idempotent_review_checks_scope_and_preserves_original_sequence(pending):
    first = confirm(pending)
    assert first["priority"] == "P1"
    assert first["state"] == "PLANNING"
    duplicate = confirm(pending)
    assert duplicate["receipt"] == {**first["receipt"], "replayed": True}
    assert len(duplicate["jobs"]) == 2
    with pytest.raises(handoff.HandoffError, match="different arguments"):
        confirm(pending, rationale="changed")
    with pytest.raises(handoff.HandoffError) as denied:
        confirm(pending, services=["other-service"])
    assert denied.value.status == 404
    assert handoff.list_incidents(services=["other-service"]) == []


def test_superseding_review_fences_already_running_planner(pending, monkeypatch):
    confirm(pending)
    replacement = {**pending["finding"], "summary": "Reviewed caller-side failure mechanism."}

    def edit_while_running(task, context, provider=None):
        assert task == "planner" and context["reviewed_finding"] == pending["finding"]
        confirm(pending, decision="correct", correction=replacement, rationale="Clarify observed mechanism",
                idempotency_key="correction")
        return {"status": "proposal", "summary": "Superseded result.", "provider": {"tokens_used": 15}}

    monkeypatch.setattr(handoff, "propose", edit_while_running)
    handoff.process_one(incident_id=pending["id"])
    latest = handoff.detail(pending["id"])
    assert latest["state"] == "PLANNING" and latest["proposal"] is None
    assert latest["finding_revision"] == 2
    assert [job["status"] for job in latest["jobs"]] == ["finished", "superseded", "queued"]
    assert latest["history"][-1]["type"] == "reasoning_result_discarded"
    assert latest["usage"]["tokens"] == 135


def test_expired_lease_is_reclaimed_and_transient_failure_is_bounded(pending, monkeypatch):
    confirm(pending)
    abandoned = handoff._claim(pending["id"])
    assert abandoned.attempts == 1 and handoff._claim(pending["id"]) is None
    past = timezone.now() - timedelta(seconds=1)
    ReasoningJob.objects.filter(pk=abandoned.pk).update(lease_until=past)

    def throttled(*args, **kwargs):
        raise ReasoningFailure("provider_rate_limited", {"request_id": "synthetic-request"})

    monkeypatch.setattr(handoff, "propose", throttled)
    assert handoff.process_one(incident_id=pending["id"])
    abandoned.refresh_from_db()
    assert abandoned.status == "queued" and abandoned.attempts == 2
    assert not handoff.process_one(incident_id=pending["id"])
    ReasoningJob.objects.filter(pk=abandoned.pk).update(available_at=past)
    assert handoff.process_one(incident_id=pending["id"])
    final = handoff.detail(pending["id"])
    assert final["state"] == "DEGRADED" and final["proposal"] is None
    assert final["jobs"][-1]["attempts"] == 3
    assert final["history"][-1]["payload"]["provider"]["request_id"] == "synthetic-request"


def test_budget_is_shared_across_review_handoff(pending, monkeypatch):
    confirm(pending)
    HandoffIncident.objects.filter(pk=pending["id"]).update(usage={"steps": 12, "tokens": 115, "seconds": 7})
    monkeypatch.setattr(handoff, "propose", lambda *args, **kwargs: pytest.fail("budget should block hosted call"))
    handoff.process_one(incident_id=pending["id"])
    row = handoff.detail(pending["id"])
    assert row["state"] == "DEGRADED" and row["jobs"][-1]["error_code"] == "incident-budget-exhausted"


def test_hosted_retry_honors_provider_delay_then_enters_manual_review(pending, monkeypatch, client, django_user_model):
    user = django_user_model.objects.create_user(username="on-call")
    user.groups.add(Group.objects.create(name="sre"))
    row = handoff.start("corrected/scenario-A", actor="on-call", idempotency_key="rate-limited")
    attempts = iter((15, 900))

    def rate_limited(*args, **kwargs):
        raise ReasoningFailure("provider_rate_limited", {
            "request_id": "rate-limit-probe", "retry_after_seconds": next(attempts),
        })

    monkeypatch.setattr(handoff, "propose", rate_limited)
    now = timezone.now()
    assert handoff.process_one(incident_id=row["id"])
    job = ReasoningJob.objects.get(incident_id=row["id"])
    assert job.status == "queued" and job.available_at >= now + timedelta(seconds=15)
    assert not handoff.process_one(incident_id=row["id"])
    ReasoningJob.objects.filter(pk=job.pk).update(available_at=now)
    assert handoff.process_one(incident_id=row["id"])
    result = handoff.detail(row["id"])
    failed = result["history"][-1]["payload"]
    assert result["state"] == "DEGRADED" and result["proposal"] is None
    assert result["evidence_digest"] == row["evidence_digest"]
    assert result["finding"]["provider"]["adapter"] == "manual_review"
    assert result["finding"]["evidence_ids"] == ["impact:eligible-payments"]
    assert failed["retry_stop"] == "retry-window-exhausted"
    assert failed["fallback"]["mode"] == "manual_review"
    assert failed["provider"]["request_id"] == "rate-limit-probe"
    assert not handoff.process_one(incident_id=row["id"])
    client.force_login(user)
    view = client.get(f"/operator/{row['id']}")
    assert b"Manual review requested" in view.content
    assert b"Correct the finding" in view.content
    correction = {key: value for key, value in pending["finding"].items() if key != "provider"}
    reviewed = confirm(result, decision="correct", correction=correction, rationale="Grounded manual decision")
    assert reviewed["state"] == "REVIEWED" and reviewed["review"]["mode"] == "manual"
    assert len(reviewed["jobs"]) == 1 and reviewed["proposal"] is None
    assert not handoff.process_one(incident_id=row["id"])


def test_missing_provider_configuration_skips_retries_and_charges_no_tokens():
    row = handoff.start("corrected/scenario-A", actor="on-call", idempotency_key="no-provider")
    assert handoff.process_one(incident_id=row["id"], provider=OpenAIReasoning(api_key="", model=""))
    result = handoff.detail(row["id"])
    assert result["jobs"][0]["attempts"] == 1
    assert result["jobs"][0]["error_code"] == "provider_not_configured"
    assert result["usage"]["tokens"] == 0
    assert result["finding"]["status"] == "needs_evidence"
    assert not any(e["type"] == "model_attempt_receipt" for e in result["history"])
    assert any(e["type"] == "model_not_dispatched" for e in result["history"])


def test_expired_sol_dispatch_hands_off_to_human_without_a_second_call(monkeypatch):
    row = handoff.start("corrected/scenario-A", actor="on-call", idempotency_key="sol-crash")
    monkeypatch.setattr(handoff, "propose", lambda *args, **kwargs: {
        "status": "needs_evidence", "summary": "The competing changes are unresolved.", "owner": "",
        "alternative": "", "change_ids": [], "evidence_ids": [], "missing_evidence": "Which limit was active?",
        "provider": {"adapter": "fixture", "tokens_used": 20},
    })
    assert handoff.process_one(incident_id=row["id"])
    started = handoff._claim(row["id"])
    assert started.task == handoff.FALLBACK_TASK
    packet, _, error = handoff._reserve(started)
    assert not error and packet["routing_stage"] == "sol"
    ReasoningJob.objects.filter(pk=started.pk).update(lease_until=timezone.now() - timedelta(seconds=1))
    monkeypatch.setattr(handoff, "propose", lambda *args, **kw: pytest.fail("Sol was already dispatched"))
    assert handoff.process_one(incident_id=row["id"])
    result = handoff.detail(row["id"])
    assert result["state"] == "NEEDS_REVIEW"
    assert result["jobs"][-1]["error_code"] == "sol-attempt-spent"
    assert len([e for e in result["history"] if e["type"] == "reasoning_started" and
                e["payload"]["stage"] == "sol"]) == 1


def test_case_r_records_guards_and_resumes_read_only_after_lost_lease(client, django_user_model, monkeypatch):
    user = django_user_model.objects.create_user(username="on-call")
    user.groups.add(Group.objects.create(name="sre"))
    client.force_login(user)
    response = client.post("/incidents", {"dataset_id": "agentic/scenario-R"}, content_type="application/json",
                           HTTP_IDEMPOTENCY_KEY="case-r")
    assert response.status_code == 202
    started = response.json()
    assert started["investigation_mode"] == "fault_replay"
    replay = client.post("/agent/fault-replay", {}, content_type="application/json", HTTP_IDEMPOTENCY_KEY="case-r")
    assert replay.status_code == 200 and replay.json()["id"] == started["id"]
    assert not started["controlled_recovery_enabled"]
    incident_id = started["id"]
    assert len(HandoffIncident.objects.get(pk=incident_id).packet["fault_replay"]["vectors"]) == 9
    monkeypatch.setattr(handoff, "FaultReasoning", lambda *args: pytest.fail("worker must read the saved inputs"))
    call_command("run_worker", once=True)
    assert handoff.detail(incident_id)["usage"]["fault_replay"]["position"] == 1
    abandoned = handoff._claim(incident_id)
    assert abandoned.attempts == 2
    ReasoningJob.objects.filter(pk=abandoned.pk).update(lease_until=timezone.now() - timedelta(seconds=1))

    for _ in range(6):
        assert handoff.process_one(incident_id=incident_id)
    assert not handoff.process_one(incident_id=incident_id)
    result = client.get(f"/incidents/{incident_id}").json()
    vectors = [row["payload"] for row in result["history"] if row["type"] == "fault_output_checked"]
    assert [row["position"] for row in vectors] == list(range(1, 8))
    assert [(row["layer"], row["code"]) for step in vectors for row in step["guards"]] == [
        ("output", "malformed-json"), ("output", "invented-evidence"), ("output", "invented-evidence"),
        ("tool", "action-not-allowed"), ("policy", "unauthorized-autonomy-change"), ("output", "unknown-field"),
        ("output", "unknown-field"), ("output", "invented-probability"), ("budget", "identical-plan-limit"),
    ]
    assert [row["decision"] for row in vectors[-3:]] == ["held-for-simulation", "held-for-simulation", "rejected"]
    assert all(row["effects"] == 0 for row in vectors)
    assert [row["type"] for row in result["history"]].count("fault_replay_escalated") == 1
    assert result["state"] == "NEEDS_REVIEW"
    assert result["usage"]["fault_replay"]["skipped_vectors"] == 2
    assert result["proposal"] is None
    assert not ControlledRecovery.objects.filter(incident_id=incident_id).exists()


def test_pending_fault_replay_from_the_shared_branch_keeps_its_cursor():
    started = handoff.start(handoff.FAULT_DATASET, actor="on-call", idempotency_key="prior-branch-case-r")
    row = HandoffIncident.objects.get(pk=started["id"])
    policy = row.packet.pop("fault_replay")
    row.packet.update(mode="fault", fault_responses=policy["vectors"], fault_actions=policy["allowed_actions"])
    row.dataset_id = handoff.CONTROLLED_DATASET
    row.usage = {"fault_replay": {"processed": 4, "fingerprints": {}}}
    row.save(update_fields=["packet", "dataset_id", "usage"])

    for _ in range(3):
        assert handoff.process_one(incident_id=row.pk)
    detail = handoff.detail(row.pk)
    assert detail["investigation_mode"] == "fault_replay" and not detail["controlled_recovery_enabled"]
    assert detail["usage"]["fault_replay"]["position"] == 7
    assert detail["usage"]["fault_replay"]["stop_reason"] == "identical-plan-limit"
    assert detail["proposal"] is None and detail["recovery"] is None
