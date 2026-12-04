"""Exercise Django sessions, CSRF, PostgreSQL and the worker through the operator routes."""
import json
import os

import pytest
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import Client

from adapters.persistence.models import HandoffIncident, HandoffReceipt, ReasoningJob


pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]
DATASET = "corrected/scenario-A"
CUTOFF = "2026-12-03T02:05:00+06:00"
CHANGES = ["CFG-014", "CFG-014b"]
CITATIONS = ["impact:eligible-payments", "MET-A3", "MET-A4", "MET-A7", *CHANGES]


def signed_in(username, group):
    password = "test-only-operator-passphrase"
    user = User.objects.create_user(username, password=password)
    user.groups.add(Group.objects.get_or_create(name=group)[0])
    client = Client(enforce_csrf_checks=True)
    assert client.get("/operator/login").status_code == 200
    response = client.post("/operator/login", {
        "username": username, "password": password,
        "csrfmiddlewaretoken": client.cookies[settings.CSRF_COOKIE_NAME].value,
    })
    assert response.status_code == 302
    return client


def command(client, path, key, **body):
    return client.post(path, body, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key,
                       HTTP_X_CSRFTOKEN=client.cookies[settings.CSRF_COOKIE_NAME].value)


def start(sre, **params):
    response = command(sre, "/incidents", "start", dataset_id=DATASET, **params)
    assert response.status_code == 202, response.content
    return response.json()


@pytest.fixture
def provider_wire(monkeypatch):
    calls = []
    monkeypatch.setenv("OPENAI_API_KEY", "unit-test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-6.2-sol")
    monkeypatch.setenv("OPENAI_SERVICE_TIER", "fast")

    def exchange(payload, api_key):
        assert api_key == "unit-test-key"
        assert payload["model"] == "gpt-6.2-sol"
        assert payload["service_tier"] == "fast"
        role = payload["text"]["format"]["name"]
        packet = json.loads(payload["input"])
        calls.append((role, packet))
        if role == "investigator" and packet["cutoff"] == CUTOFF:
            answer = {
                "status": "finding", "summary": "Caller-side UO/503s coincide with the two applied ledger pool limits.",
                "alternative": "Caller overflow and healthy replicas weigh against an upstream server outage.",
                "owner": "TEAM-LEDGER", "evidence_ids": CITATIONS, "change_ids": CHANGES, "missing_evidence": "",
            }
        elif role == "investigator":
            answer = {
                "status": "needs_evidence", "summary": "Payment counts alone cannot distinguish caller overflow from upstream errors.",
                "alternative": "", "owner": "", "evidence_ids": ["impact:eligible-payments"], "change_ids": [],
                "missing_evidence": "Is there a covered caller-side overflow metric or trace?",
            }
        else:
            answer = {
                "status": "proposal", "action": "propose_revert", "summary": "Restore the two reviewed ledger limits.",
                "target": "ledger-service", "change_ids": CHANGES, "evidence_ids": CITATIONS,
                "expected_signal": "Payment failures and caller-side overflow fall.",
                "verification": "Measure eligible payments over a covered post-sync interval.",
                "rollback": "Pause and return to the operator if the payment error rate remains elevated.",
                "missing_evidence": "",
            }
        return {"id": "resp_" + role, "status": "completed", "model": "gpt-6.2-sol",
                "service_tier": "fast" if role == "investigator" else "default",
                "usage": {"input_tokens": 42, "output_tokens": 37},
                "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(answer)}]}]}

    monkeypatch.setattr("adapters.reasoning.openai.request_response", exchange)
    return calls


def test_corrected_a_through_named_review_to_saved_proposal(provider_wire, monkeypatch, tmp_path):
    path = tmp_path / ".env"
    path.write_text("OPENAI_API_KEY=unit-test-key\nOPENAI_MODEL=gpt-6.2-sol\nOPENAI_SERVICE_TIER=fast\n",
                    encoding="utf-8")
    monkeypatch.setattr(settings, "ENV_FILE", path)
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.delenv("OPENAI_MODEL")
    monkeypatch.delenv("OPENAI_SERVICE_TIER")
    sre = signed_in("oncall-sre", "sre")
    owner = signed_in("payments-owner", "owner:payments-api")
    other = signed_in("unrelated-owner", "owner:notification-service")
    initial = start(sre)
    url = "/incidents/" + initial["id"]
    review_url = url + "/attribution"
    page = "/operator/" + initial["id"]
    assert initial["priority"] == "P1" and initial["state"] == "INVESTIGATING"
    assert initial["cutoff"] == CUTOFF and not provider_wire
    assert (initial["impact"]["failed"], initial["impact"]["eligible"]) == (4260, 30000)
    assert command(sre, "/incidents", "start", dataset_id=DATASET).json()["id"] == initial["id"]
    assert Client().get(url).status_code == 401
    assert other.get(url).status_code == 404 and other.get("/incidents").json()["items"] == []

    call_command("run_worker", once=True)
    finding = owner.get(url).json()
    assert finding["state"] == "AWAITING_REVIEW"
    assert finding["finding"]["evidence_ids"] == CITATIONS
    assert finding["finding"]["provider"]["response_id"] == "resp_investigator"
    assert finding["finding"]["provider"]["requested_service_tier"] == "fast"
    assert finding["finding"]["provider"]["service_tier"] == "fast"
    call_command("run_worker", once=True)
    assert [role for role, _ in provider_wire] == ["investigator"]
    assert b"CFG-014" in owner.get(page).content

    review = {"decision": "confirm", "finding_revision": 1, "evidence_digest": finding["evidence_digest"]}
    assert owner.post(review_url, review, content_type="application/json").status_code == 403
    assert command(other, review_url, "scope", actor="oncall-sre", role="sre", **review).status_code == 404
    assert command(owner, review_url, "stale", **{**review, "finding_revision": 9}).status_code == 409
    assert command(owner, review_url, "old", **{**review, "evidence_digest": "changed"}).status_code == 409
    response = owner.post(page + "/attribution", {
        **review, "idempotency_key": "accepted", "csrfmiddlewaretoken": owner.cookies[settings.CSRF_COOKIE_NAME].value,
    })
    assert response.status_code == 302 and response.url == page
    pending = command(owner, review_url, "accepted", **review)
    assert pending.status_code == 200
    queued = pending.json()
    assert queued["receipt"]["replayed"] and queued["state"] == "PLANNING"
    assert [(job["task"], job["priority"]) for job in queued["jobs"]] == [("investigator", "P1"), ("planner", "P1")]
    assert queued["review"]["actor"] == "payments-owner" and queued["proposal"] is None
    call_command("run_worker", once=True)

    assert [role for role, _ in provider_wire] == ["investigator", "planner"]
    planner_input = provider_wire[-1][1]
    assert planner_input["finding_revision"] == queued["review"]["finding_revision"] == 1
    assert planner_input["reviewed_finding"]["evidence_ids"] == CITATIONS
    assert planner_input["cutoff"] == CUTOFF
    assert "OPENAI_API_KEY" not in os.environ
    monkeypatch.setattr(settings, "ENV_FILE", tmp_path / "no-credentials.env")
    saved = sre.get(url).json()
    proposal = saved["proposal"]
    assert saved["state"] == "PROPOSED" and proposal["finding_revision"] == 1
    assert proposal["review"] == queued["review"]
    assert proposal["evidence_digest"] == finding["evidence_digest"]
    assert proposal["provider"]["response_id"] == "resp_planner"
    assert proposal["provider"]["requested_service_tier"] == "fast"
    assert proposal["provider"]["service_tier"] == "default"
    assert {(p["change_id"], p["from_value"], p["to_value"], p["base_revision"]) for p in proposal["patch"]} == {
        ("CFG-014", "20", "200", "a41f9c2"), ("CFG-014b", "10", "1024", "a41f9c2"),
    }
    assert b"ledger-service" in sre.get(page).content
    assert sre.get(url).json()["proposal"] == proposal and len(provider_wire) == 2


def test_early_snapshot_abstains_and_cannot_be_confirmed(provider_wire):
    sre = signed_in("oncall-sre", "sre")
    initial = start(sre, as_of="2026-12-03T02:01:00+06:00")
    url = "/incidents/" + initial["id"]
    assert initial["priority"] == "P2"
    call_command("run_worker", once=True)
    packet = provider_wire[0][1]
    assert packet["impact"]["eligible"] == 6000 and packet["impact"]["coverage"] == pytest.approx(0.2)
    assert all(row["kind"] not in {"metric", "log", "span"} for row in packet["evidence"])
    finding = sre.get(url).json()
    assert finding["state"] == "NEEDS_REVIEW" and finding["finding"]["missing_evidence"]
    assert command(sre, url + "/attribution", "premature", decision="confirm", finding_revision=1,
                   evidence_digest=finding["evidence_digest"]).status_code == 409
    assert len(sre.get(url).json()["jobs"]) == 1


def test_series_only_fixture_is_available_for_diagnosis_without_opening_a_hosted_incident():
    sre = signed_in("oncall-sre", "sre")
    dataset_id = "advanced/scenario-I"

    diagnosis = sre.get(f"/api/datasets/{dataset_id}/diagnosis")
    assert diagnosis.status_code == 200
    assert diagnosis.json()["dataset_id"] == dataset_id

    response = command(sre, "/incidents", "advanced-start", dataset_id=dataset_id)
    assert response.status_code == 404
    assert response.json()["error"] == "unknown-dataset"
    assert not HandoffIncident.objects.exists()
    assert not ReasoningJob.objects.exists()
    assert not HandoffReceipt.objects.exists()


def test_h1_correction_reaches_planner_as_a_new_revision(provider_wire):
    sre = signed_in("reviewing-sre", "sre")
    url = "/incidents/" + start(sre)["id"]
    call_command("run_worker", once=True)
    snapshot = sre.get(url).json()
    replacement = {k: v for k, v in snapshot["finding"].items() if k != "provider"}
    replacement["summary"] = "The caller exhausted both configured ledger pool limits after the observed sync."
    res = command(sre, url + "/attribution", "amended", decision="correct", correction=replacement,
                  finding_revision=1, evidence_digest=snapshot["evidence_digest"], rationale="Clarified the mechanism.")
    assert res.status_code == 202, res.content
    call_command("run_worker", once=True)
    stored = sre.get(url).json()
    assert stored["state"] == "PROPOSED"
    assert stored["proposal"]["finding_revision"] == stored["review"]["finding_revision"] == 2
    assert provider_wire[-1][1]["reviewed_finding"]["summary"] == replacement["summary"]
    assert stored["proposal"]["review"]["decision"] == "correct"
    original = next(e for e in stored["history"]
                    if e["type"] == "reasoning_finished" and e["actor"] == "investigator")
    assert original["payload"]["result"]["summary"] == snapshot["finding"]["summary"]


def assert_live_response(result):
    provider = result["provider"]
    assert provider["adapter"] == "openai"
    assert provider["response_id"] and provider["request_id"]
    assert provider["input_tokens"] > 0 and provider["output_tokens"] > 0
    return provider["response_id"]


paid_openai = pytest.mark.skipif(os.environ.get("RUN_LIVE_OPENAI") != "1", reason="set RUN_LIVE_OPENAI=1 to run paid acceptance")


@pytest.mark.live_openai
@paid_openai
def test_live_openai_corrected_a():
    # With explicit opt-in, missing credentials or an ungrounded real response must fail the acceptance run.
    sre = signed_in("live-test-oncall", "sre")
    initial = start(sre)
    url = "/incidents/" + initial["id"]
    call_command("run_worker", once=True)
    finding = sre.get(url).json()
    assert finding["state"] == "AWAITING_REVIEW", finding["jobs"]
    assert set(CHANGES) == set(finding["finding"]["change_ids"])
    finding_response = assert_live_response(finding["finding"])
    assert command(sre, url + "/attribution", "live-review", decision="confirm",
                   finding_revision=finding["finding_revision"], evidence_digest=finding["evidence_digest"]).status_code == 202
    call_command("run_worker", once=True)
    result = sre.get(url).json()
    assert result["state"] == "PROPOSED", result["jobs"]
    assert {p["change_id"] for p in result["proposal"]["patch"]} == set(CHANGES)
    assert assert_live_response(result["proposal"]) != finding_response
    assert result["proposal"]["review"]["actor"] == "live-test-oncall"

    early = command(sre, "/incidents", "live-early", dataset_id=DATASET, as_of="2026-12-03T02:01:00+06:00")
    assert early.status_code == 202
    call_command("run_worker", once=True)
    withheld = sre.get("/incidents/" + early.json()["id"]).json()
    assert withheld["state"] == "NEEDS_REVIEW", withheld["jobs"]
    assert withheld["finding"]["status"] == "needs_evidence" and withheld["finding"]["missing_evidence"]
    assert assert_live_response(withheld["finding"]) != finding_response
    assert withheld["proposal"] is None
