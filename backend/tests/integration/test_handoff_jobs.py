"""Replay, fencing and scheduling at the persisted handoff boundary."""
from datetime import timedelta

import pytest
from django.utils import timezone

from adapters.persistence import handoff
from adapters.persistence.models import HandoffIncident, ReasoningJob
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
        "evidence_ids": ["impact:eligible-payments", change["id"], log["id"]],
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
