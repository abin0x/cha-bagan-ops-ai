import pytest
from django.contrib.auth.models import Group

from adapters.persistence import handoff
from adapters.persistence.learning import review_advice
from adapters.persistence.models import HandoffIncident


pytestmark = [pytest.mark.db, pytest.mark.django_db]


def test_scoped_correction_changes_later_review_advice_with_identical_evidence(client, django_user_model):
    sre = django_user_model.objects.create_user(username="on-call")
    sre.groups.add(Group.objects.create(name="sre"))
    owner = django_user_model.objects.create_user(username="payments-owner")
    owner.groups.add(Group.objects.create(name="owner:payments-api"))

    def start(dataset, key, *, reuse=True):
        client.force_login(sre)
        response = client.post("/incidents", {"dataset_id": dataset, "reuse_prior_review": reuse},
                               content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)
        assert response.status_code == 202
        incident_id = response.json()["id"]
        assert handoff.process_one(incident_id=incident_id)
        return client.get(f"/incidents/{incident_id}").json()

    source = start("advanced/scenario-I", "source")
    original = {key: value for key, value in source["finding"].items() if key != "provider"}
    corrected = {**original, "summary": "The pending-request limit bound first. The nearby deploy lacks the reporter signature."}
    client.force_login(owner)
    response = client.post(f"/incidents/{source['id']}/attribution", {
        "decision": "correct", "finding_revision": source["finding_revision"],
        "evidence_digest": source["evidence_digest"], "rationale": "Correct the ordering and preserve the reporter evidence.",
        "correction": corrected,
    }, content_type="application/json", HTTP_IDEMPOTENCY_KEY="learn")
    assert response.status_code == 202
    accepted = response.json()
    assert accepted["review"]["actor"] == "payments-owner"
    assert accepted["review"]["lesson"]["signature"]["mechanism"] == "connection_pool_overflow"
    assert accepted["post_incident_review"]["evidence_ids"] == corrected["evidence_ids"]
    assert accepted["post_incident_review"]["human_decision"] == "correct"
    event = accepted["history"][-1]["payload"]
    assert event["previous_finding"]["summary"] == original["summary"]
    assert event["finding"]["summary"] == corrected["summary"]

    control = start("variants/stats-missing", "control", reuse=False)
    later = start("variants/stats-missing", "later")
    assert control["evidence_digest"] == later["evidence_digest"]
    assert control["finding"] == later["finding"]
    assert control["review_advice"]["decision"] == "review-current-evidence"
    assert later["review_advice"]["decision"] == "inspect-compatible-correction"
    suggestion = later["review_advice"]["suggestion"]
    assert suggestion["source_incident_id"] == source["id"]
    assert suggestion["source_finding_revision"] == accepted["finding_revision"]
    assert suggestion["reviewed_by"] == "payments-owner"
    assert set(suggestion["current_evidence_ids"]) <= {row["id"] for row in later["evidence"]}
    assert "CHG-005" in suggestion["current_evidence_ids"] and "CHG-006" not in suggestion["current_evidence_ids"]
    assert later["state"] == "AWAITING_REVIEW" and later["review"] is None and later["proposal"] is None
    assert later["history"][-1]["payload"]["review_advice"] == later["review_advice"]
    assert b"correction reviewed by payments-owner" in client.get(f"/operator/{later['id']}").content

    later_packet = HandoffIncident.objects.get(pk=later["id"]).packet
    other_service = {**later_packet, "scope": "other-service"}
    changed_policy = {**later_packet, "learning_policy": "new-policy"}
    missing_signal = {**later_packet, "evidence": [row for row in later_packet["evidence"] if row["kind"] not in {"log", "span"}]}
    for packet in (other_service, changed_policy, missing_signal):
        assert review_advice(packet, True)["suggestion"] is None

    unaffected = start("variants/http2", "other-field")
    assert unaffected["review_advice"]["suggestion"] is None
    assert unaffected["state"] == "AWAITING_REVIEW"
