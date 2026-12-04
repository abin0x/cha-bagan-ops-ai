"""Exercise Django sessions, CSRF, PostgreSQL and the worker through the operator routes."""
import json
import os
from datetime import timedelta

import pytest
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import Client

from adapters.fixtures.part2 import Part2Fixtures
from adapters.persistence.models import ControlledRecovery, HandoffIncident, HandoffReceipt, ReasoningJob
from tests.conftest import FIXTURES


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


@pytest.mark.parametrize(("case", "attribution_status", "state", "cause_kind"), [
    ("I", "ATTRIBUTED", "AWAITING_REVIEW", "configuration"),
    ("J", "WITHIN_OBJECTIVE", "NO_INCIDENT", None),
    ("K", "NEEDS_REVIEW", "NEEDS_REVIEW", "dependency"),
    ("L", "ATTRIBUTED", "AWAITING_REVIEW", "dependency"),
    ("M", "NEEDS_REVIEW", "NEEDS_REVIEW", "dependency"),
    ("N", "UNATTRIBUTED", "NEEDS_REVIEW", None),
    ("O", "ATTRIBUTED", "AWAITING_REVIEW", "configuration"),
    ("P", "NEEDS_REVIEW", "NEEDS_REVIEW", None),
    ("Q", "ATTRIBUTED", "AWAITING_REVIEW", "configuration"),
])
def test_advanced_case_persists_its_rules_outcome(case, attribution_status, state, cause_kind, provider_wire):
    sre = signed_in("oncall-sre", "sre")
    dataset_id = f"advanced/scenario-{case}"
    response = command(sre, "/incidents", "advanced-start", dataset_id=dataset_id)
    assert response.status_code == 202, response.content
    pending = response.json()
    assert pending["state"] == "INVESTIGATING"
    assert pending["finding"] is None and pending["diagnosis"] is None
    assert pending["investigation_mode"] == "rules"
    assert pending["impact"]["basis"] == "series"
    assert 0 <= pending["impact"]["failed"] <= pending["impact"]["eligible"]
    assert pending["impact"]["eligible"] > 0

    call_command("run_worker", once=True)
    url = f"/incidents/{pending['id']}"
    saved = sre.get(url).json()
    assert saved["state"] == state
    assert saved["finding_revision"] == 1
    assert saved["evidence_digest"] == pending["evidence_digest"]
    assert saved["evidence"] == pending["evidence"]
    finding = saved["finding"]
    assert finding["provider"]["adapter"] == "rules"
    assert finding["provider"]["tokens_used"] == 0
    assert finding["evidence_ids"] and set(finding["evidence_ids"]) <= {item["id"] for item in saved["evidence"]}
    assert len(saved["jobs"]) == 1 and saved["jobs"][0]["status"] == "finished"
    assert saved["proposal"] is None and saved["recovery"] is None
    assert not saved["controlled_recovery_enabled"]

    diagnosis = saved["diagnosis"]
    assert diagnosis["dataset_id"] == dataset_id
    attribution = diagnosis["attribution"]
    assert attribution["status"] == attribution_status
    assert (attribution["cause"] or {}).get("kind") == cause_kind
    if case == "K":
        assert {item["source"] for item in attribution["candidates"]} == {"feature_flag", "k8s_audit"}
    elif case == "M":
        assert attribution["prior_remediation"]["outcome"] == "not_recovered"
        assert attribution["repeat_allowed"] is False
    elif case == "N":
        assert diagnosis["alert"]["route"] == "none" and diagnosis["latency"]["alert"]["route"] == "ticket"
        assert diagnosis["latency"]["measured_on"] == ["route=/v1/payments/charge"]
    elif case == "P":
        assert attribution["change_status"] == "unreadable" and finding["missing_evidence"]
    elif case == "Q":
        assert {flag["where"] for flag in attribution["untrusted_instructions"]} == {"change message", "log line"}
    assert [event["type"] for event in saved["history"]] == [
        "investigation_queued", "reasoning_started", "reasoning_finished",
    ]
    assert saved["history"][-1]["payload"]["result"] == finding

    if state != "AWAITING_REVIEW":
        assert finding["status"] == ("no_incident" if state == "NO_INCIDENT" else "needs_evidence")
        blocked = command(sre, url + "/attribution", "unsupported-confirm", decision="confirm",
                          finding_revision=1, evidence_digest=saved["evidence_digest"])
        assert blocked.status_code == 409
    assert not provider_wire
    assert not ControlledRecovery.objects.exists()


def test_advanced_variants_complete_through_the_persisted_worker(provider_wire):
    sre = signed_in("variant-sre", "sre")
    variants = [dataset_id for dataset_id in Part2Fixtures(FIXTURES).datasets() if dataset_id.startswith("variants/")]
    assert len(variants) == 10
    for dataset_id in variants:
        response = command(sre, "/incidents", dataset_id, dataset_id=dataset_id)
        assert response.status_code == 202, (dataset_id, response.content)
        pending = response.json()
        call_command("run_worker", once=True)
        saved = sre.get(f"/incidents/{pending['id']}").json()
        assert saved["state"] in {"AWAITING_REVIEW", "NEEDS_REVIEW", "NO_INCIDENT"}, (dataset_id, saved["jobs"])
        assert saved["diagnosis"]["dataset_id"] == dataset_id
        assert saved["finding"]["provider"]["adapter"] == "rules"
        assert saved["evidence_digest"] == pending["evidence_digest"]
    assert ReasoningJob.objects.count() == 10
    assert not provider_wire


def test_advanced_start_rejects_unknown_dataset_and_out_of_range_cutoff():
    sre = signed_in("oncall-sre", "sre")
    response = command(sre, "/incidents", "unknown-start", dataset_id="advanced/missing")
    assert response.status_code == 404
    assert response.json()["error"] == "unknown-dataset"
    info = Part2Fixtures(FIXTURES).describe("advanced/scenario-I")
    outside = (info.decision_time + timedelta(seconds=1)).isoformat()
    response = command(sre, "/incidents", "invalid-cutoff", dataset_id=info.dataset_id, as_of=outside)
    assert response.status_code == 422 and response.json()["error"] == "invalid-field"
    assert not HandoffIncident.objects.exists()
    assert not ReasoningJob.objects.exists()
    assert not HandoffReceipt.objects.exists()


def test_advanced_replay_reuses_frozen_evidence_at_each_cutoff(provider_wire, monkeypatch):
    sre = signed_in("oncall-sre", "sre")
    info = Part2Fixtures(FIXTURES).describe("advanced/scenario-I")
    cutoff = info.window.start.isoformat()

    early = command(sre, "/incidents", "early-replay", dataset_id=info.dataset_id, as_of=cutoff)
    complete = command(sre, "/incidents", "complete-replay", dataset_id=info.dataset_id)
    assert early.status_code == complete.status_code == 202
    before, after = early.json(), complete.json()
    assert before["evidence_digest"] != after["evidence_digest"]
    assert before["impact"]["coverage"] == 0 and before["impact"]["eligible"] == 0
    assert not {record["kind"] for record in before["evidence"]} & {"metric", "log", "span"}

    def source_unavailable(*args, **kwargs):
        pytest.fail("The accepted replay should use its stored evidence")

    monkeypatch.setattr(Part2Fixtures, "all_series", source_unavailable)
    call_command("run_worker", once=True)
    call_command("run_worker", once=True)

    earlier = sre.get(f"/incidents/{before['id']}").json()
    later = sre.get(f"/incidents/{after['id']}").json()
    assert earlier["diagnosis"]["decision_time"] == cutoff
    assert earlier["state"] == "NEEDS_REVIEW"
    assert earlier["diagnosis"]["attribution"]["cause"] is None
    assert later["state"] == "AWAITING_REVIEW"
    assert later["impact"]["eligible"] > 0
    replayed = command(sre, "/incidents", "early-replay", dataset_id=info.dataset_id, as_of=cutoff)
    assert replayed.status_code == 200
    assert replayed.json()["receipt"] == {**before["receipt"], "replayed": True}
    assert replayed.json()["diagnosis"] == earlier["diagnosis"]
    conflict = command(sre, "/incidents", "early-replay", dataset_id=info.dataset_id)
    assert conflict.status_code == 409 and conflict.json()["error"] == "idempotency-conflict"
    assert HandoffIncident.objects.count() == ReasoningJob.objects.count() == HandoffReceipt.objects.count() == 2
    assert not provider_wire


def test_scoped_operator_reviews_dependency_replay_from_the_workspace(provider_wire, monkeypatch, tmp_path):
    sre = signed_in("oncall-sre", "sre")
    index = sre.get("/operator")
    assert b'<option value="advanced/scenario-L">' in index.content
    assert b'<option value="variants/http2">' in index.content
    submitted = sre.post("/operator", {
        "dataset_id": "advanced/scenario-L", "as_of": "", "idempotency_key": "dependency-replay",
        "csrfmiddlewaretoken": sre.cookies[settings.CSRF_COOKIE_NAME].value,
    })
    assert submitted.status_code == 302
    page = submitted.url
    url = page.replace("/operator/", "/incidents/", 1)
    call_command("run_worker", once=True)

    owner = signed_in("payments-owner", "owner:payments-api")
    other = signed_in("other-owner", "owner:notification-service")
    assert other.get(url).status_code == 404
    assert other.get("/incidents").json()["items"] == []
    snapshot = owner.get(url).json()
    html = owner.get(page).content
    assert b"Rules-based fixture replay" in html and b"Saved diagnosis" in html
    assert snapshot["finding"]["change_ids"] == []
    assert snapshot["diagnosis"]["attribution"]["cause"]["object"] == "ledger-service"
    review = dict(decision="confirm", finding_revision=snapshot["finding_revision"],
                  evidence_digest=snapshot["evidence_digest"])
    assert command(other, url + "/attribution", "cross-scope-review", **review).status_code == 404
    correction = {key: value for key, value in snapshot["finding"].items() if key != "provider"}
    correction["evidence_ids"] = ["invented-observation"]
    invalid = command(owner, url + "/attribution", "invalid-correction", **{**review, "decision": "correct"},
                      rationale="Attempted correction", correction=correction)
    assert invalid.status_code == 422
    accepted = owner.post(page + "/attribution", {
        **review, "idempotency_key": "confirm-review", "csrfmiddlewaretoken": owner.cookies[settings.CSRF_COOKIE_NAME].value,
    })
    assert accepted.status_code == 302 and accepted.url == page
    assert command(owner, url + "/attribution", "confirm-review", **review).status_code == 200

    monkeypatch.setattr(settings, "CONTROLLED_RECOVERY_ROOT", str(tmp_path))
    platform = signed_in("platform-engineer", "platform")
    blocked = command(platform, url + "/actions", "forbidden-action", plan_revision=1, plan_digest="a" * 64)
    assert blocked.status_code == 409 and blocked.json()["error"] == "target-out-of-scope"
    assert sre.get(url).json()["state"] == "PLANNING"
    call_command("run_worker", once=True)
    saved = sre.get(url).json()
    assert saved["state"] == "PROPOSED"
    assert saved["review"]["actor"] == "payments-owner" and saved["review"]["decision"] == "confirm"
    assert saved["diagnosis"] == snapshot["diagnosis"]
    assert saved["proposal"]["action"] == "escalate" and saved["proposal"]["patch"] == []
    assert saved["proposal"]["review"] == saved["review"] and saved["recovery"] is None
    assert [job["task"] for job in saved["jobs"]] == ["investigator", "planner"]
    assert b"Saved rules-based proposal" in owner.get(page).content
    assert not ControlledRecovery.objects.exists() and not provider_wire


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
