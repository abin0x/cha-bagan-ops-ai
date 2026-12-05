"""The audit trail, overview and platform health reads: signed in, scoped, and built from stored records."""
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from adapters.persistence import handoff
from adapters.persistence.models import ReasoningJob, WorkerHeartbeat
from tests.integration.test_investigator_handoff import DATASET, command, provider_wire, signed_in, start  # noqa: F401


pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]
READS = ("/history", "/history/kill-switch", "/overview", "/platform-health")


def test_every_read_needs_a_named_operator():
    anonymous = Client()
    for path in READS:
        response = anonymous.get(path)
        assert response.status_code == 401, path
        assert response.json()["error"] == "authentication-required"


def test_history_names_people_and_the_agent_and_filters_by_kind(provider_wire):
    sre = signed_in("sre-audit", "sre")
    incident = start(sre)["id"]
    assert handoff.process_one(incident_id=incident) is True

    feed = sre.get("/history").json()
    assert feed["total"] == len(feed["items"]) >= 3
    assert feed["types"] == sorted(set(feed["types"]))
    first, *rest = sorted(feed["items"], key=lambda item: item["seq"])
    assert first["type"] == "investigation_queued" and first["incident_id"] == incident
    assert first["actor"] == {"id": "sre-audit", "name": "sre-audit", "role": "sre", "kind": "human"}
    assert first["incident_title"].endswith(DATASET) and DATASET in first["rationale"]
    assert {item["actor"]["kind"] for item in rest} == {"agent"}
    times = [item["at"] for item in feed["items"]]
    assert times == sorted(times, reverse=True)

    humans = sre.get("/history?actor=human").json()
    assert [item["type"] for item in humans["items"]] == ["investigation_queued"]
    reasoning = sre.get("/history?type=reasoning").json()
    assert reasoning["total"] >= 2 and all(item["type"].startswith("reasoning") for item in reasoning["items"])
    assert sre.get("/history?limit=1").json()["items"][0]["id"] == feed["items"][0]["id"]
    assert sre.get("/history?actor=robot").status_code == 422
    assert sre.get("/history?limit=0").status_code == 422

    one = sre.get(f"/history/{incident}").json()
    assert one["entity_id"] == incident
    assert [item["seq"] for item in one["items"]] == sorted(item["seq"] for item in one["items"])
    missing = sre.get("/history/no-such-entity")
    assert missing.status_code == 404 and missing.json()["error"] == "not-found"


def test_an_owner_reads_only_their_services_and_never_the_kill_switch(provider_wire):
    sre = signed_in("sre-scope", "sre")
    incident = start(sre)["id"]
    switch = command(sre, "/control/kill-switch", "stop-1", active=True, version=0, rationale="drill")
    assert switch.json()["active"] is True, switch.content
    scope = sre.get(f"/history/{incident}").json()["items"][0]["incident_title"].split(" · ")[0]

    assert sre.get("/history/kill-switch").json()["items"][0]["rationale"] == "drill"
    stranger = signed_in("owner-elsewhere", "owner:some-other-service")
    assert stranger.get("/history").json() == {"total": 0, "types": [], "items": []}
    assert stranger.get(f"/history/{incident}").status_code == 404
    assert stranger.get("/history/kill-switch").status_code == 404
    assert stranger.get("/overview?range=1h").json()["kpis"]["open_incidents"] == 0
    assert stranger.get(f"/overview?dataset={DATASET}").status_code == 404

    owner = signed_in("owner-here", f"owner:{scope}")
    assert {item["incident_id"] for item in owner.get("/history").json()["items"]} == {incident}
    assert owner.get("/overview?range=1h").json()["kpis"]["open_incidents"] == 1

    merchant = signed_in("merchant-console", f"merchant:{scope}:M-1007")
    for path in (*READS, f"/history/{incident}"):
        assert merchant.get(path).status_code == 403


def test_overview_counts_incidents_and_reads_the_newest_incidents_dataset(provider_wire):
    sre = signed_in("sre-overview", "sre")
    incident = start(sre)["id"]
    body = sre.get("/overview?range=1h").json()
    assert body["dataset_id"] == DATASET and body["range"] == "1h" and body["bucket_minutes"] == 5
    assert len(body["series"]) == 12 and body["simulated_series"] is False
    assert body["window"]["end"] == body["decision_time"]
    kpis = body["kpis"]
    assert kpis["open_incidents"] == 1 and kpis["resolved"] == 0 and kpis["kill_switch"] is False
    assert kpis["requests"] == sum(p["requests"] or 0 for p in body["series"])
    assert kpis["failures"] == sum(p["failures"] or 0 for p in body["series"])
    assert {part["key"]: part["count"] for part in body["lifecycle"]}["investigating"] == 1
    assert body["queue"] == []                      # nothing waits on a person yet
    [slo] = body["slos"]
    assert slo["journey"] == DATASET and 0 <= slo["budget_remaining"] <= 1 and slo["burn_tier"] == 1

    assert handoff.process_one(incident_id=incident) is True
    body = sre.get("/overview?range=1h").json()
    assert body["queue"] == [] and body["kpis"]["needs_human"] == 0
    assert sre.get(f"/incidents/{incident}").json()["state"] == "PLANNING"
    assert handoff.process_one(incident_id=incident) is True
    body = sre.get("/overview?range=1h").json()
    [waiting] = body["queue"]
    assert waiting["id"] == incident and waiting["lifecycle"] == "AWAITING_APPROVAL"
    assert waiting["severity"] == "SEV-1" and body["kpis"]["by_severity"]["SEV-1"] == 1
    assert body["kpis"]["needs_human"] == 1
    assert sre.get("/overview?range=2h").status_code == 422
    assert sre.get("/overview?dataset=nowhere/none").status_code == 404


def test_platform_health_reports_the_worker_and_the_queue_age_alert(provider_wire):
    sre = signed_in("sre-health", "sre")
    body = sre.get("/platform-health").json()
    components = {item["key"]: item for item in body["components"]}
    assert components["database"]["status"] == "ready"
    assert components["worker"]["status"] == "down" and body["worker"]["state"] == "absent"
    alerts = {item["name"]: item for item in body["alerts"]}
    assert alerts["Worker stalled"]["state"] == "firing"
    assert alerts["Action queue too old"]["state"] == "clear"

    WorkerHeartbeat.objects.create(worker_id="worker-test", last_seen=timezone.now(), openai_configured=True)
    start(sre)
    ReasoningJob.objects.update(queued_at=timezone.now() - timedelta(seconds=90))
    body = sre.get("/platform-health").json()
    components = {item["key"]: item for item in body["components"]}
    assert components["worker"]["status"] == "ready" and components["reasoning"]["status"] == "ready"
    assert body["worker"]["backlog"] == 1 and body["worker"]["queue_age_s"] >= 90
    alerts = {item["name"]: item for item in body["alerts"]}
    assert alerts["Worker stalled"]["state"] == "clear"
    backlog = alerts["Action queue too old"]
    assert backlog["state"] == "firing" and backlog["transitions"][0]["state"] == "firing"
    assert body["last_event_seq"] >= 1 and body["source_profile"] == "live"
