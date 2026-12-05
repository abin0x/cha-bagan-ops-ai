"""Exercise the actual provider adapter and worker against a controlled HTTPS transport."""

import json
from collections import deque
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.utils import timezone

from adapters.persistence.models import ControlledRecovery, ReasoningJob
from tests.integration.test_investigator_handoff import CHANGES, CITATIONS, command, signed_in, start


pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]


@pytest.fixture
def clock(monkeypatch):
    # Model defaults hold their original clock callable before pytest patches timezone.now.
    current = timezone.now() + timedelta(minutes=1)
    monkeypatch.setattr(timezone, "now", lambda: current)

    def advance(moment):
        nonlocal current
        assert moment >= current
        current = moment

    return advance


@pytest.fixture
def provider_http(monkeypatch):
    calls, replies = [], deque()
    monkeypatch.setenv("OPENAI_API_KEY", "disposable-model-failure-test-key")
    monkeypatch.setenv("OPENAI_MODEL", "model-failure-test-model")
    monkeypatch.setenv("OPENAI_SERVICE_TIER", "")

    class Connection:
        def __init__(self, host, timeout):
            assert host == "api.openai.com" and timeout > 0

        def request(self, method, path, body, headers):
            assert (method, path) == ("POST", "/v1/responses")
            assert headers["Authorization"] == "Bearer disposable-model-failure-test-key"
            calls.append(json.loads(body))

        def getresponse(self):
            assert replies, "unexpected provider request"
            response = replies.popleft()
            if isinstance(response, BaseException):
                raise response
            status, document, retry_after = response
            headers = {"x-request-id": f"wire-{len(calls)}", "retry-after": retry_after}
            return SimpleNamespace(
                status=status,
                read=lambda limit: json.dumps(document).encode()[:limit],
                getheader=lambda name, default=None: headers.get(name.lower(), default),
            )

        def close(self):
            pass

    monkeypatch.setattr("adapters.reasoning.openai.HTTPSConnection", Connection)
    return calls, replies


def finding(summary):
    return {
        "status": "finding", "summary": summary,
        "alternative": "Caller-side overflow weighs against an upstream server outage.",
        "owner": "TEAM-LEDGER", "evidence_ids": CITATIONS, "change_ids": CHANGES, "missing_evidence": "",
    }


def completed_investigation():
    return {
        "id": "resp_after_retry", "status": "completed", "model": "model-failure-test-model",
        "usage": {"input_tokens": 42, "output_tokens": 37},
        "output": [{"type": "message", "role": "assistant", "content": [{
            "type": "output_text",
            "text": json.dumps(finding("Caller-side 503s followed the two applied pool limits.")),
        }]}],
    }


def test_provider_rate_limit_then_server_error_retries_and_publishes_one_finding(provider_http, clock):
    calls, replies = provider_http
    replies.extend([
        (429, {"error": {"code": "rate_limit_exceeded"}}, "7"),
        (503, {}, None),
        (200, completed_investigation(), None),
    ])
    sre = signed_in("retry-transport-sre", "sre")
    initial = start(sre)
    path = f"/incidents/{initial['id']}"

    for attempt, reason, delay in ((1, "provider_rate_limited", 7), (2, "provider_unavailable", 4)):
        call_command("run_worker", once=True)
        job = ReasoningJob.objects.get(incident_id=initial["id"])
        assert (job.attempts, job.status, job.error_code) == (attempt, "queued", reason)
        assert job.available_at == timezone.now() + timedelta(seconds=delay)
        pending = sre.get(path).json()
        assert pending["finding"] is None
        retry = pending["history"][-1]
        assert retry["type"] == "reasoning_queued"
        assert retry["payload"]["retry_at"] == job.available_at.isoformat()
        assert retry["payload"]["provider"]["request_id"] == f"wire-{attempt}"
        call_command("run_worker", once=True)
        assert len(calls) == attempt
        clock(job.available_at)

    call_command("run_worker", once=True)
    saved = sre.get(path).json()
    assert (saved["state"], saved["finding_revision"]) == ("PLANNING", 1)
    assert saved["finding"]["provider"]["request_id"] == "wire-3"
    assert saved["finding"]["provider"]["response_id"] == "resp_after_retry"
    assert saved["evidence_digest"] == initial["evidence_digest"] and len(calls) == 3
    assert [(job["task"], job["status"]) for job in saved["jobs"]] == [
        ("investigator", "finished"), ("planner", "queued")]
    assert not replies and not ControlledRecovery.objects.exists()


def test_exhausted_timeouts_allow_scoped_manual_correction_without_model_dispatch(provider_http, clock):
    calls, replies = provider_http
    replies.extend(TimeoutError("simulated provider timeout") for _ in range(3))
    sre = signed_in("timeout-transport-sre", "sre")
    owner = signed_in("timeout-payments-owner", "owner:payments-api")
    unrelated = signed_in("timeout-unrelated-owner", "owner:notification-service")
    initial = start(sre)
    path = f"/incidents/{initial['id']}"

    for attempt in range(1, 4):
        call_command("run_worker", once=True)
        job = ReasoningJob.objects.get(incident_id=initial["id"])
        assert (job.attempts, job.error_code) == (attempt, "provider_timeout")
        if attempt < 3:
            assert job.status == "queued"
            clock(job.available_at)

    held = owner.get(path).json()
    assert held["state"] == "DEGRADED" and job.status == "failed"
    assert held["finding"]["status"] == "needs_evidence"
    assert held["finding"]["provider"]["adapter"] == "manual_review"
    assert held["evidence"] == initial["evidence"] and held["evidence_digest"] == initial["evidence_digest"]
    failure = held["history"][-1]["payload"]
    assert failure["fallback"]["mode"] == "manual_review" and failure["retry_stop"] == "attempt-limit"
    assert b"Manual review requested" in owner.get(f"/operator/{initial['id']}").content

    review = {
        "decision": "correct", "finding_revision": held["finding_revision"],
        "evidence_digest": held["evidence_digest"], "rationale": "The scoped owner reviewed the saved evidence.",
        "correction": finding("The saved caller measurements support the applied ledger pool change."),
    }
    review_path = path + "/attribution"
    assert command(unrelated, review_path, "unrelated-correction", **review).status_code == 404
    stale = {**review, "evidence_digest": "0" * 64}
    assert command(owner, review_path, "stale-correction", **stale).status_code == 409
    response = command(owner, review_path, "manual-correction", **review)
    assert response.status_code == 202, response.content
    reviewed = response.json()
    assert (reviewed["state"], reviewed["finding_revision"]) == ("REVIEWED", held["finding_revision"] + 1)
    assert reviewed["review"]["actor"] == "timeout-payments-owner" and reviewed["review"]["mode"] == "manual"
    assert reviewed["finding"]["summary"] == review["correction"]["summary"]
    assert reviewed["proposal"] is None and reviewed["recovery"] is None

    clarification = {
        **review, "finding_revision": reviewed["finding_revision"], "rationale": "Clarify the scope of the measured effect.",
        "correction": finding("The saved caller measurements support both applied ledger pool limits."),
    }
    amended = command(owner, review_path, "manual-correction-update", **clarification)
    assert amended.status_code == 202, amended.content
    revised = amended.json()
    assert (revised["state"], revised["finding_revision"]) == ("REVIEWED", reviewed["finding_revision"] + 1)
    assert revised["review"]["mode"] == "manual" and revised["proposal"] is None
    call_command("run_worker", once=True)
    assert len(calls) == 3 and not replies
    assert ReasoningJob.objects.count() == 1 and not ControlledRecovery.objects.exists()


@pytest.mark.parametrize(("status", "code", "expected"), [
    (401, "invalid_api_key", "provider_credentials"),
    (429, "insufficient_quota", "provider_quota"),
    (400, "invalid_json_schema", "provider_schema_unsupported"),
])
def test_permanent_provider_error_enters_manual_review_after_one_call(provider_http, status, code, expected):
    calls, replies = provider_http
    replies.append((status, {"error": {"code": code}}, "5"))
    sre = signed_in("permanent-transport-sre", "sre")
    initial = start(sre)
    call_command("run_worker", once=True)
    call_command("run_worker", once=True)
    held = sre.get(f"/incidents/{initial['id']}").json()
    assert held["state"] == "DEGRADED" and held["evidence_digest"] == initial["evidence_digest"]
    assert held["finding"]["provider"]["adapter"] == "manual_review"
    job, = held["jobs"]
    assert (job["status"], job["error_code"], job["attempts"]) == ("failed", expected, 1)
    assert held["history"][-1]["payload"]["provider"]["request_id"] == "wire-1"
    assert len(calls) == 1 and not replies and not ControlledRecovery.objects.exists()
