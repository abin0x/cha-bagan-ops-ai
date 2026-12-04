"""Controlled additions to J, M and P, kept separate from the organizer datasets."""
import json
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import accumulate

from adapters.config.ports_file import load_ports
from config.container import build
from core.slo.series import activity
from entrypoints.api import slo
from tests.conftest import FIXTURES, ROOT

MINUTE = timedelta(minutes=1)


def _official(case):
    path = FIXTURES / "advanced" / f"scenario-{case}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _counter(document, name, **labels):
    return next(
        series for series in document["counters"]
        if series["name"] == name and all(series["labels"].get(key) == value for key, value in labels.items())
    )


def _snapshot_root(root, name, document):
    folder = root / "supplemental"
    folder.mkdir()
    (folder / f"{name}.json").write_text(json.dumps(document), encoding="utf-8")
    ports = load_ports(ROOT / "config" / "ports.yaml")
    return build(replace(ports, fixtures_root=str(root), audit_store="memory", reasoning="rules"))


def test_j_supplemental_demand_crosses_the_older_limit_before_the_recent_noise(tmp_path):
    document = _official("J")
    change = next(event for event in document["change_events"] if event.get("path") == "destinationrules/ledger-service.yaml")
    limit = int(change["current"])
    points = document["window"]["points"]
    decision = datetime.fromisoformat(document["window"]["end"])

    # Model one controlled caller ramp. Each concurrent slot above the limit accounts
    # for 60 rejected connection attempts in that minute. The shipped J is flat.
    offered = [48] * (points - 12) + [48, 51, 54, 57, 60, 63, 68, 72, 80, 85, 88, 90]
    first_rejection = next(index for index, count in enumerate(offered) if count > limit)
    onset = decision - (points - first_rejection) * MINUTE
    rejected = list(accumulate(max(0, count - limit) * 60 for count in offered))
    overflow = _counter(document, "envoy_cluster_upstream_cx_overflow")
    caller_errors = _counter(document, "istio_requests_total", reporter="source", response_flags="UO")
    overflow["values"] = rejected
    caller_errors["values"] = rejected
    document["counters"].extend([
        {"name": "supplemental_offered_connections", "type": "gauge", "labels": overflow["labels"], "values": offered},
        {"name": "envoy_cluster_upstream_cx_active", "type": "gauge", "labels": overflow["labels"],
         "values": [min(count, limit) for count in offered]},
    ])

    box = _snapshot_root(tmp_path, "j-demand-ramp", document)
    dataset_id = "supplemental/j-demand-ramp"
    before = box.diagnose(dataset_id, as_of=onset).attribution
    assert before.status == "WITHIN_OBJECTIVE" and before.cause is None

    bundle, diagnosis = box.diagnosis_snapshot(dataset_id)
    attribution = diagnosis.attribution
    mechanism = next(item for item in attribution.mechanisms if item.id == "connection_pool_overflow")
    assert mechanism.first_seen == onset and mechanism.ongoing
    witnessed = {series.name: dict(series.points) for series in bundle.series if series.kind == "gauge"}
    assert witnessed["supplemental_offered_connections"][onset - MINUTE] == limit
    assert witnessed["supplemental_offered_connections"][onset] > limit
    assert witnessed["envoy_cluster_upstream_cx_active"][onset] == limit
    evidence_ids = {ref.id for ref in mechanism.evidence}
    assert {series.name for series in bundle.series if series.id in evidence_ids} >= {
        "envoy_cluster_upstream_cx_overflow", "istio_requests_total",
    }
    assert attribution.status == "NEEDS_REVIEW" and attribution.confidence == "possible"
    assert attribution.cause.object == "DestinationRule/ledger-service"
    field, = attribution.cause.fields
    assert (field.field, field.previous_value, field.current_value) == (change["field"], "200", "60")
    assert onset - field.effective_at > timedelta(hours=2)
    assert any("Deployment/notification-service" in item.reason for item in attribution.ruled_out)


def test_m_supplemental_retry_signal_persists_after_sync_without_replaying_the_revert(tmp_path, client, monkeypatch):
    document = _official("M")
    applied = next(event for event in document["change_events"] if event.get("revision") == "aa31b78")
    synced_at = datetime.fromisoformat(applied["at"])
    start = datetime.fromisoformat(document["window"]["start"])
    decision = datetime.fromisoformat(document["window"]["end"])
    points = document["window"]["points"]
    assert not any("upstream_rq_retry" in series["name"] for series in document["counters"])
    retry_start = synced_at + MINUTE
    retries_per_minute = 180
    labels = _counter(document, "envoy_cluster_upstream_cx_overflow")["labels"]
    document["counters"].append({
        "name": "envoy_cluster_upstream_rq_retry", "labels": labels,
        "values": list(accumulate(
            retries_per_minute if start + index * MINUTE >= retry_start else 0 for index in range(points)
        )),
    })

    box = _snapshot_root(tmp_path, "m-retry-pressure", document)
    dataset_id = "supplemental/m-retry-pressure"
    series, = box.metrics.series(dataset_id, "envoy_cluster_upstream_rq_retry", box.metrics.describe(dataset_id).window)
    after_sync = activity(series, retry_start, decision)
    assert after_sync.total == 13 * retries_per_minute
    monkeypatch.setattr(slo, "container", lambda: box)
    response = client.get(f"/api/datasets/{dataset_id}/diagnosis")
    assert response.status_code == 200
    outcome = response.json()
    attribution = outcome["attribution"]
    retry, = [item for item in attribution["mechanisms"] if item["id"] == "retry_amplification"]
    assert retry["ongoing"] and retry["role"] == "amplifier"
    assert retry["first_seen"] == retry_start.isoformat()
    assert retry["evidence"] == [{"dataset_id": dataset_id, "id": series.id, "kind": "metric"}]
    assert attribution["prior_remediation"]["at"] == synced_at.isoformat()
    assert attribution["prior_remediation"]["outcome"] == "not_recovered"
    assert attribution["outcome_note"].startswith("cause removed, symptom persists")
    assert attribution["repeat_allowed"] is False and outcome["incident"] is True
    assert outcome["proposal"]["accepted"] and outcome["proposal"]["plan"]["action"] == "escalate"


def test_p_supplemental_scrape_gap_at_rewritten_change_stays_unattributed(tmp_path):
    document = _official("P")
    rewrite = next(event for event in document["change_events"] if event.get("path") == "(history rewritten)")
    at = datetime.fromisoformat(rewrite["at"])
    start = datetime.fromisoformat(document["window"]["start"])
    first = (at - start) // MINUTE
    for series in document["counters"]:
        series["values"][first:first + 2] = [None, None]

    box = _snapshot_root(tmp_path, "p-aligned-gap", document)
    dataset_id = "supplemental/p-aligned-gap"
    result = box.diagnose(dataset_id)
    assert result.report.no_data_steps == 4  # two shipped gaps and two controlled gaps
    sample_times = {sample.start for sample in result.report.timeline}
    assert at - MINUTE in sample_times
    assert {at, at + MINUTE}.isdisjoint(sample_times)
    assert result.attribution.status == "NEEDS_REVIEW" and result.attribution.cause is None
    assert result.attribution.change_status == "unreadable"
