"""Accepted commands can be recovered with their original identity and current authorization."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import quote

import pytest
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.db import connections
from django.test import Client

from adapters.persistence.models import EventRecord, HandoffReceipt, ReasoningJob
from tests.integration.test_investigator_handoff import DATASET, command, provider_wire, signed_in


pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]


def test_concurrent_start_and_lost_reply_resolve_to_one_receipt():
    sre = signed_in("receipt-sre", "sre")
    key = "read/after-retry"
    submit_together = Barrier(2, timeout=5)

    def submit():
        replica = Client(enforce_csrf_checks=True)
        replica.cookies.update(sre.cookies)
        submit_together.wait()
        try:
            response = command(replica, "/incidents", key, dataset_id=DATASET)
            return response.status_code, response.json()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(submit) for _ in range(2)]
        replies = sorted((request.result() for request in requests), key=lambda reply: reply[0])

    (replay_status, replay), (original_status, original) = replies
    assert (replay_status, original_status) == (200, 202), replies
    assert replay["id"] == original["id"]
    assert replay["receipt"] == {**original["receipt"], "replayed": True}

    url = "/commands/" + quote(key, safe="")
    recovered = sre.get(url)
    assert recovered.status_code == 200 and "no-store" in recovered["Cache-Control"]
    assert recovered.json() == {
        "key": key, "incident_id": original["id"], "command": "start",
        "status": "accepted", "message": "The command was accepted.", "replayed": False,
        "event_seq": original["receipt"]["event_seq"], "incident_version": original["receipt"]["event_seq"],
        "event_type": "investigation_queued",
        "accepted_at": original["history"][0]["occurred_at"], "effect_id": None,
    }
    conflict = command(sre, "/incidents", key, dataset_id="corrected/scenario-B")
    assert conflict.status_code == 409 and conflict.json()["error"] == "idempotency-conflict"
    assert sre.get(url).json() == recovered.json()
    assert HandoffReceipt.objects.count() == ReasoningJob.objects.count() == 1
    assert EventRecord.objects.filter(stream_id=original["id"]).count() == 1
    attempts = sre.get(url, {"include_attempts": "1"}).json()["attempts"]
    assert [(record["type"], record["actor"]) for record in attempts] == [
        ("action_replayed", "receipt-sre"), ("command_conflicted", "receipt-sre"),
    ]


def test_lookup_requires_both_receipt_author_and_current_incident_scope(provider_wire):
    sre = signed_in("author", "sre")
    another_sre = signed_in("other-sre", "sre")
    owner = signed_in("owner", "owner:payments-api")
    key = "same-key"
    created = command(sre, "/incidents", key, dataset_id=DATASET).json()
    incident_id = created["id"]
    url = f"/commands/{key}"

    assert Client().get(url).status_code == 401
    assert another_sre.get(url).status_code == owner.get(url).status_code == 404
    assert sre.get(url, {"incident_id": "invalid"}).status_code == 422
    assert sre.get(url, {"command": "invalid"}).status_code == 422

    call_command("run_worker", once=True)
    finding = sre.get(f"/incidents/{incident_id}").json()
    review = command(sre, f"/incidents/{incident_id}/attribution", key, decision="confirm",
                     finding_revision=finding["finding_revision"], evidence_digest=finding["evidence_digest"])
    assert review.status_code == 202, review.json()
    assert sre.get(url).json()["error"] == "ambiguous-receipt"
    resolved = sre.get(url, {"incident_id": incident_id, "command": "review"})
    assert resolved.status_code == 200
    assert resolved.json()["event_seq"] == review.json()["receipt"]["event_seq"]
    assert resolved.json()["event_type"] == "finding_reviewed"
    assert sre.get(url, {"incident": incident_id, "route": "attribution"}).json() == resolved.json()

    user = User.objects.get(username="author")
    user.groups.set([Group.objects.get_or_create(name="owner:ledger-service")[0]])
    assert sre.get(url, {"incident_id": incident_id, "command": "review"}).status_code == 404
