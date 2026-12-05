from datetime import datetime, timedelta, timezone
from fractions import Fraction
from types import SimpleNamespace

import pytest

from adapters.live_telemetry import TelemetryUnavailable
from adapters.persistence.models import ControlledRecovery, EventRecord, HandoffIncident, ReasoningJob, WorkerHeartbeat
from adapters.remediation.local_git import LocalGitRecovery
from core.slo.engine import ladder
from core.slo.policy import Tier
from tests.unit.test_controlled_git import PATCH


pytestmark = pytest.mark.django_db


def test_metrics_read_the_shared_heartbeat_queue_and_failures(client):
    instant = datetime.now(timezone.utc)
    WorkerHeartbeat.objects.create(worker_id="private-worker-name", last_seen=instant)
    incident = HandoffIncident.objects.create(dataset_id="case", scope="test", packet={}, state="INVESTIGATING")
    ReasoningJob.objects.create(incident=incident, task="investigator", input_revision=0, priority="P1")
    for version, event, payload in [(1, "reasoning_started", {}), (2, "reasoning_queued", {}),
                                    (3, "reasoning_failed", {"error_code": "incident-budget-exhausted"})]:
        EventRecord.objects.create(stream_id=str(incident.pk), version=version, type=event, actor="private-actor",
                                   occurred_at=instant, payload=payload)

    response = client.get("/metrics")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/plain; version=0.0.4")
    body = response.content.decode()
    assert f"cha_bagan_worker_heartbeat_timestamp_seconds {instant.timestamp()}\n" in body
    assert "cha_bagan_worker_queued_jobs 1\n" in body
    assert "cha_bagan_reasoning_attempts_total 1\n" in body
    assert "cha_bagan_reasoning_retries_total 1\n" in body
    assert "cha_bagan_reasoning_failures_total 1\n" in body
    assert "cha_bagan_reasoning_budget_stops_total 1\n" in body
    assert "private-" not in body and str(incident.pk) not in body


def test_metrics_count_only_hosted_receipts_and_distinct_verified_incidents(client):
    instant = datetime.now(timezone.utc)
    def record(stream, version, kind, **payload):
        EventRecord.objects.create(stream_id=stream, version=version, type=kind, actor="private-actor",
                                   occurred_at=instant, payload=payload)

    for index, (adapter, status, inputs, outputs) in enumerate([
        ("openai", "measured", 15, 5), ("openai", "partial", None, 2),
        ("openai", "unknown", None, None), ("scripted", "measured", 100, 200),
    ], start=1):
        record("private-run", index, "model_attempt_receipt", provider={
            "adapter": adapter, "usage_status": status, "input_tokens": inputs, "output_tokens": outputs})
    for version in (5, 6):
        record("private-run", version, "controlled_recovery_measured", verification={"status": "verified", "digest": "ok"})
    record("private-incomplete", 1, "controlled_recovery_measured", verification={"status": "verified"})
    body = client.get("/metrics").content.decode()
    assert "cha_bagan_hosted_attempt_receipts_total 3\n" in body
    assert "cha_bagan_hosted_fully_metered_attempts_total 1\n" in body
    assert 'cha_bagan_hosted_reported_tokens_total{direction="input"} 15\n' in body
    assert 'cha_bagan_hosted_reported_tokens_total{direction="output"} 7\n' in body
    assert "cha_bagan_independently_verified_incidents_total 1\n" in body
    assert "private-" not in body


def test_metrics_distinguish_controller_lag_from_unobserved_and_matching(client, tmp_path, settings):
    settings.CONTROLLED_RECOVERY_ROOT = tmp_path
    target = LocalGitRecovery(tmp_path)
    incident = HandoffIncident.objects.create(dataset_id="case", scope="payments-api", packet={}, state="AWAITING_APPLY")
    identity = str(incident.pk)
    recovery = ControlledRecovery.objects.create(incident=incident, plan_revision=1, plan_digest="a" * 64)
    opened = target.open_pull_request(identity, str(recovery.effect_id), 1, PATCH)
    now = datetime.now(timezone.utc)
    target.controller_tick(identity, now)
    recovery.details = {"merge": target.merge(identity, opened)}
    recovery.save(update_fields=["details"])

    assert b'cha_bagan_controller_revisions{state="mismatched"} 1\n' in client.get("/metrics").content
    target.controller_tick(identity, now + timedelta(seconds=1))
    resolved = client.get("/metrics").content
    assert b'cha_bagan_controller_revisions{state="mismatched"} 0\n' in resolved
    assert b'cha_bagan_controller_revisions{state="matching"} 1\n' in resolved

    other = HandoffIncident.objects.create(dataset_id="case", scope="payments-api", packet={}, state="AWAITING_APPLY")
    ControlledRecovery.objects.create(incident=other, plan_revision=1, plan_digest="b" * 64,
                                      details={"merge": recovery.details["merge"]})
    assert b'cha_bagan_controller_revisions{state="unobserved"} 1\n' in client.get("/metrics").content


def test_metrics_for_database_outage_contain_no_freshness_claim(client, monkeypatch):
    monkeypatch.setattr("entrypoints.api.health._database_check", lambda: {"status": "down"})
    response = client.get("/metrics")
    assert response.status_code == 200 and response.content == b"cha_bagan_database_ready 0\n"


def test_slo_metrics_preserve_missing_coverage_and_pair_boundaries(client, monkeypatch):
    moment = datetime(2026, 12, 3, 2, 5, tzinfo=timezone.utc)
    minute = timedelta(minutes=1)
    tier = Tier(1, 2 * minute, minute, Fraction(2), "page")
    options = {"min_requests": 20, "sample_step": minute}
    missing_long = ladder([(moment - minute, 100, 2)], (tier,), moment, moment - 2 * minute, moment,
                          Fraction(1, 100), "covered_v1", ">=", **options)
    measured_pairs = ladder([(moment - 2 * minute, 100, 2), (moment - minute, 100, 2)],
                            (tier,), moment, moment - 2 * minute, moment, Fraction(1, 100),
                            "covered_v1", ">", **options)
    live = SimpleNamespace(service="payments-api")
    evaluation = SimpleNamespace(report=SimpleNamespace(tiers=missing_long))

    def evaluate(dataset, *, policy):
        assert dataset == "live/payments-api" and policy.service == "payments-api"
        return evaluation

    box = SimpleNamespace(ports=SimpleNamespace(live=live), evaluate_slo=evaluate)
    monkeypatch.setattr("entrypoints.api.health.container", lambda: box)
    response = client.get("/metrics/slo").content.decode()
    assert 'cha_bagan_slo_window_coverage{service="payments-api",tier="1",action="page",window="long"} 0.5' in response
    assert 'cha_bagan_slo_window_breaching{service="payments-api",tier="1",action="page",window="long"}' not in response
    assert 'cha_bagan_slo_window_breaching{service="payments-api",tier="1",action="page",window="short"} 1' in response

    evaluation.report.tiers = measured_pairs
    result = client.get("/metrics/slo").content.decode()
    assert 'cha_bagan_slo_window_breaching{service="payments-api",tier="1",action="page",window="long"} 0' in result
    assert 'cha_bagan_slo_window_breaching{service="payments-api",tier="1",action="page",window="short"} 0' in result

    def unavailable(*_args, **_kwargs):
        raise TelemetryUnavailable("prometheus")

    box.evaluate_slo = unavailable
    assert client.get("/metrics/slo").content == b'cha_bagan_slo_source_available{service="payments-api"} 0\n'
