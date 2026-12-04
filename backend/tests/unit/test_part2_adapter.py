"""The time-series fixture reader: translation at the boundary, nothing guessed."""
import builtins
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest

from adapters.fixtures.catalog import FixtureCatalog
from adapters.fixtures.part1 import Part1Fixtures, UnknownDataset
from adapters.fixtures.part2 import ANSWER_FLAGS, COMMENTARY_KEYS, EVENT_COMMENTARY, Part2Fixtures
from core.domain.telemetry import TimeWindow
from tests.conftest import FIXTURES


@pytest.fixture(scope="module")
def source():
    return Part2Fixtures(FIXTURES)


def whole(source, dataset_id):
    info = source.describe(dataset_id)
    return TimeWindow(info.window.start - timedelta(days=30), info.window.end + timedelta(seconds=1))


def test_datasets_are_found_by_listing_and_the_part_one_files_are_left_alone(source):
    ids = source.datasets()
    assert len(ids) == 19
    assert all("/" in item and not item.startswith(("original/", "corrected/", "agentic/")) for item in ids)


def test_the_catalog_serves_both_readers_under_one_port(source):
    catalog = FixtureCatalog([Part1Fixtures(FIXTURES), source])
    ids = catalog.datasets()
    assert len(ids) == len(set(ids)) == 16 + 19
    for dataset_id in (ids[0], ids[-1]):
        assert catalog.describe(dataset_id).dataset_id == dataset_id
    with pytest.raises(UnknownDataset):
        catalog.describe("advanced/no-such-file")


def test_commentary_and_answer_flags_never_leave_the_reader(source):
    for dataset_id in source.datasets():
        document = source._document(dataset_id)
        assert not (COMMENTARY_KEYS & set(document)), dataset_id
        for change in source.changes(dataset_id, whole(source, dataset_id)):
            assert not (EVENT_COMMENTARY & set(change.attributes)), (dataset_id, change.id)
        for item in source.environment(dataset_id).get("sync_windows", []):
            assert not (ANSWER_FLAGS & set(item)), dataset_id


def test_the_listing_file_is_never_opened(monkeypatch):
    opened = []
    real_open = builtins.open

    def spy(file, *args, **kwargs):
        opened.append(str(file).replace("\\", "/"))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    fresh = Part2Fixtures(FIXTURES)
    for dataset_id in fresh.datasets()[:2]:
        fresh.describe(dataset_id)
    assert opened
    assert not [name for name in opened if name.rsplit("/", 1)[-1].startswith("index.")]


def test_series_have_one_sample_per_step_and_a_missing_scrape_stays_missing(source):
    dataset_id = source.datasets()[0]
    info = source.describe(dataset_id)
    series = source.all_series(dataset_id, info.window)
    assert series and all(s.dataset_id == dataset_id for s in series)
    first = series[0]
    assert first.points[0][0] == info.window.start
    assert first.points[1][0] - first.points[0][0] == timedelta(minutes=1)
    assert any(value is None for _, value in first.points), "the scrape gap is kept as None"
    assert {s.kind for s in series} == {"counter", "gauge"}
    assert len({s.id for s in series}) == len(series)


def test_concurrent_case_reads_survive_fixture_cache_eviction():
    reader = Part2Fixtures(FIXTURES, keep=1)
    cases = reader.datasets()[:4]
    ready = Barrier(len(cases))

    def read(dataset_id):
        window = reader.describe(dataset_id).window
        cutoff = window.start + timedelta(minutes=3)
        ready.wait(timeout=15)
        return reader.all_series(dataset_id, TimeWindow(window.start, cutoff))

    with ThreadPoolExecutor(max_workers=len(cases)) as pool:
        observations = list(pool.map(read, cases))

    for dataset_id, series in zip(cases, observations):
        assert series
        assert all(item.dataset_id == dataset_id and len(item.points) == 3 for item in series)


def test_two_names_for_one_attribute_are_translated_and_unknown_names_are_kept(source):
    for dataset_id in source.datasets():
        info = source.describe(dataset_id)
        for span in source.spans(dataset_id, info.window):
            assert "http.status_code" not in span.attributes
        for line in source.logs(dataset_id, info.window):
            assert "Service_Name" not in line.attributes
            assert line.service, "the service comes from the resource or from the aliased attribute"
    document = json.loads((FIXTURES / "advanced" / "scenario-L.json").read_text(encoding="utf-8"))
    raw_keys = {a["key"] for group in document["otlp"]["logs"]["resourceLogs"] for scope in group["scopeLogs"]
                for record in scope["logRecords"] for a in record["attributes"]}
    info = source.describe("advanced/scenario-L")
    kept = {key for line in source.logs("advanced/scenario-L", info.window) for key in line.attributes}
    assert "db.system" in raw_keys and "db.system" in kept


def test_span_kind_status_parent_and_duration_are_translated(source):
    dataset_id = "advanced/scenario-N"
    spans = source.spans(dataset_id, source.describe(dataset_id).window)
    assert {s.kind for s in spans} <= {"SERVER", "CLIENT", "INTERNAL", "PRODUCER", "CONSUMER", "UNSPECIFIED"}
    assert {s.status for s in spans} <= {"OK", "ERROR", "UNSET"}
    assert all(s.parent_span_id != "" for s in spans)
    assert all(s.start is not None and s.duration_ms is not None for s in spans)
    assert all(s.start.utcoffset() == timedelta(hours=6) for s in spans)


def test_partial_replay_cannot_see_the_outcome_of_an_unfinished_span(source):
    dataset_id = "advanced/scenario-N"
    window = source.describe(dataset_id).window
    span = next(span for span in source.spans(dataset_id, window) if span.duration_ms > 0)
    completed_at = span.start + timedelta(milliseconds=span.duration_ms)
    before = TimeWindow(window.start, completed_at - timedelta(microseconds=1))
    after = TimeWindow(window.start, completed_at)
    assert span.id not in {record.id for record in source.spans(dataset_id, before, span.trace_id)}
    assert span in source.spans(dataset_id, after, span.trace_id)


def test_every_change_source_is_read_and_listed_as_searched(source):
    dataset_id = "advanced/scenario-K"
    changes = source.changes(dataset_id, whole(source, dataset_id))
    assert {c.source for c in changes} == {"git", "gitops", "k8s_audit", "feature_flag"}
    assert list(source.sources_searched(dataset_id)) == ["git", "gitops", "k8s_audit", "feature_flag"]
    assert [c.at for c in changes] == sorted(c.at for c in changes)
    git = next(c for c in changes if c.source == "git")
    assert git.attributes["object_kind"] == "DestinationRule"
    assert {"commit_sha", "previous_value", "current_value", "field", "author", "merged_by"} <= set(git.attributes)
    flag = next(c for c in changes if c.source == "feature_flag")
    assert flag.attributes["object_kind"] == "FeatureFlag" and flag.attributes["field"] == "state"
    audit = next(c for c in changes if c.source == "k8s_audit" and c.attributes["verb"] == "patch")
    assert audit.attributes["object_name"] and audit.attributes["author"]


def test_rewritten_history_arrives_as_missing_values_not_as_the_word_unknown(source):
    dataset_id = "advanced/scenario-P"
    git = [c for c in source.changes(dataset_id, whole(source, dataset_id)) if c.source == "git"]
    unreadable = [c for c in git if c.attributes.get("field") is None]
    assert len(unreadable) == 1
    assert unreadable[0].attributes["commit_sha"] is None
    assert unreadable[0].attributes["author"] is None


def test_there_are_no_request_rows_and_no_directory_and_the_reader_says_so(source):
    dataset_id = source.datasets()[0]
    info = source.describe(dataset_id)
    assert list(source.requests(dataset_id, info.window)) == []
    assert list(source.services(dataset_id)) == []
    assert info.declared_decision_time is None and info.decision_time == info.window.end


def test_a_change_event_without_a_time_is_only_visible_after_seal(tmp_path):
    original = json.loads((FIXTURES / "advanced" / "scenario-I.json").read_text(encoding="utf-8"))
    for event in original["change_events"]:
        if event["source"] == "git" and "ledger" in event.get("path", ""):
            event.pop("at")
    folder = tmp_path / "advanced"
    folder.mkdir()
    (folder / "scenario-X.json").write_text(json.dumps(original), encoding="utf-8")
    source = Part2Fixtures(tmp_path)
    dataset_id = "advanced/scenario-X"
    window = source.describe(dataset_id).window
    before = TimeWindow(window.start, window.end - timedelta(microseconds=1))
    assert all(change.at is not None for change in source.changes(dataset_id, before))
    changes = source.changes(dataset_id, whole(source, dataset_id))
    untimed = [c for c in changes if c.at is None]
    assert len(untimed) == 1
    assert untimed[0].attributes["time_known"] is False
    assert changes[-1] is untimed[0]
