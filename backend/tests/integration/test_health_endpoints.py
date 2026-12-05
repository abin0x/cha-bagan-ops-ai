from datetime import datetime, timedelta, timezone
from unittest import mock

import pytest
from django.core.management import call_command

from adapters.persistence.models import WorkerHeartbeat

pytestmark = pytest.mark.db


def test_healthz_does_not_touch_the_database(client, db, django_assert_num_queries):
    with django_assert_num_queries(0):
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response["X-Instance"]


def test_readyz_is_ready_when_the_database_answers(client, db):
    response = client.get("/readyz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"]["status"] == "ok"


def test_readyz_reports_a_missing_worker_as_degraded_but_stays_ready(client, db):
    body = client.get("/readyz").json()
    assert body["status"] == "ready"
    assert body["degraded"] == ["worker"]


def test_readyz_sees_a_fresh_worker_heartbeat(client, db):
    call_command("run_worker", "--once")
    body = client.get("/readyz").json()
    assert body["checks"]["worker"]["status"] == "ok"
    assert body["degraded"] == []


def test_stale_worker_heartbeat_is_degraded(client, db):
    WorkerHeartbeat.objects.create(worker_id="w1", last_seen=datetime.now(timezone.utc) - timedelta(minutes=5),
                                   openai_configured=True)
    worker = client.get("/readyz").json()["checks"]["worker"]
    assert worker["status"] == "degraded"
    assert worker["openai_configuration"] == "unknown"


@pytest.mark.parametrize(("worker_key", "expected"), [("test-worker-key", "configured"), ("CHANGE_ME", "missing")])
def test_api_reports_worker_configuration_from_the_heartbeat(client, db, monkeypatch, worker_key, expected):
    monkeypatch.setenv("OPENAI_API_KEY", worker_key)
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    call_command("run_worker", "--once")
    monkeypatch.delenv("OPENAI_API_KEY")
    assert client.get("/readyz").json()["checks"]["worker"]["openai_configuration"] == expected
    status = client.get("/status")
    assert status.json()["worker"]["openai_configuration"] == expected
    assert worker_key.encode() not in status.content


def test_readyz_returns_503_when_the_database_is_down(client, db):
    with mock.patch("entrypoints.api.health.connection") as broken:
        broken.cursor.side_effect = RuntimeError("connection refused")
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"]["database"]["status"] == "down"


def test_status_names_the_adapters_in_use(client, db):
    body = client.get("/status").json()
    assert body["ports"] == {"clock": "fixture", "metrics_query": "fixture", "reasoning": "rules",
                             "reasoning_loop": "single_shot", "audit_store": "postgres"}
    assert body["events_stored"] == 0
