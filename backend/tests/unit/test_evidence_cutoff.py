import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from adapters.fixtures.evidence import build_packet
from adapters.fixtures.part1 import parse_time
from config.container import container
from core.domain.telemetry import ChangeEvent, TimeWindow


DATASET = "corrected/scenario-A"


def test_full_window_totals_and_undated_spans_only_appear_at_seal(fixtures):
    window = fixtures.describe(DATASET).window
    early = TimeWindow(window.start, window.start + timedelta(minutes=1))
    assert fixtures.all_series(DATASET, early) == []
    assert fixtures.spans(DATASET, early) == []
    assert "MET-A1" in {series.id for series in fixtures.all_series(DATASET, window)}
    assert "SPN-A3" in {span.id for span in fixtures.spans(DATASET, window)}
    late_slice = TimeWindow(early.end, window.end)
    assert fixtures.all_series(DATASET, late_slice) == []
    assert fixtures.spans(DATASET, late_slice) == []


def test_revision_exposes_commit_merge_and_sync_at_their_own_cutoffs(fixtures):
    def change_by(moment):
        records = fixtures.changes(DATASET, TimeWindow(parse_time("2026-12-03T01:54:00+06:00"), parse_time(moment)))
        return {record.id: record.attributes for record in records}

    committed = change_by("2026-12-03T01:55:10+06:00")
    merged = change_by("2026-12-03T01:55:35+06:00")
    synced = change_by("2026-12-03T01:56:00+06:00")
    for key in ("CFG-014", "CFG-014b"):
        assert committed[key]["commit_sha"] == "a41f9c2"
        assert "merged_at" not in committed[key] and "synced_at" not in committed[key]
        assert "merged_at" in merged[key] and "synced_at" not in merged[key]
        assert synced[key]["synced_at"] == parse_time("2026-12-03T01:56:00+06:00")


def test_partial_packet_contains_only_observable_input():
    packet = build_packet(DATASET, "2026-12-03T02:01:00+06:00")
    assert packet["scope"] == "payments-api"
    assert packet["impact"]["eligible"] == 6000
    assert packet["impact"]["coverage"] == pytest.approx(0.2)
    assert packet["impact"]["failed"] < 4260
    assert {record["kind"] for record in packet["evidence"]} == {"impact", "change"}
    assert packet["gaps"]


def test_undated_changes_appear_only_at_the_fixture_seal(monkeypatch):
    source = container().compact_fixtures
    changes = source.changes
    undated = ChangeEvent(DATASET, "CFG-UNDATED", "git", None, {"time_known": False})
    monkeypatch.setattr(source, "changes", lambda dataset_id, window: [*changes(dataset_id, window), undated])
    seal = source.describe(DATASET).window.end

    early_packet = build_packet(DATASET, seal - timedelta(minutes=1))
    final_packet = build_packet(DATASET, seal)

    assert all(record["id"] != undated.id for record in early_packet["evidence"])
    evidence = next(record for record in final_packet["evidence"] if record["id"] == undated.id)
    assert evidence["time_known"] is False


def test_final_evidence_packet_is_citable_and_excludes_raw_free_text():
    packet = build_packet(DATASET)
    records = {record["id"]: record for record in packet["evidence"]}
    assert packet["impact"]["failed"] == 4260 and packet["impact"]["eligible"] == 30000
    assert packet["impact"]["coverage"] == 1
    assert records["MET-A2"]["value"] == 4260
    assert records["MET-A7"]["labels"]["response_flags"] == "UO"
    assert records["LOG-A1"]["trace_id"] == records["SPN-A3"]["trace_id"]
    assert records["CFG-014"]["current_value"] == "20"
    assert records["CFG-014b"]["current_value"] == "10"
    assert not ({"message", "author"} & set(records["CFG-014"]))
    assert not ({"message", "request_id"} & set(records["LOG-A1"]))
    assert packet == json.loads(json.dumps(packet))


def test_concurrent_slo_reads_use_their_own_clock():
    box = container()
    initial = box.clock.now()
    times = [parse_time(f"2026-12-03T02:0{minute}:00+06:00") for minute in (1, 3, 2)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda at: box.evaluate_slo(DATASET, as_of=at), times))
    assert [result.time_base.platform_time for result in results] == times
    assert box.clock.now() == initial
