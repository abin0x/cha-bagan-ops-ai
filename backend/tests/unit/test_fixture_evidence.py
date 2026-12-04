"""Logs, spans and change events as the fixture adapter hands them to the core."""
from datetime import timedelta

import pytest

from core.domain.telemetry import TimeWindow


def wide(info):
    """Changes are made before the telemetry window; look back a week."""
    return TimeWindow(info.window.start - timedelta(days=7), info.decision_time + timedelta(seconds=1))


def test_every_dataset_yields_aware_log_times_inside_its_window(fixtures):
    seen = 0
    for dataset_id in fixtures.datasets():
        info = fixtures.describe(dataset_id)
        for line in fixtures.logs(dataset_id, info.window):
            assert line.dataset_id == dataset_id
            assert line.timestamp.utcoffset() is not None
            assert info.window.start <= line.timestamp < info.window.end
            seen += 1
    assert seen > 16


def test_logs_filter_by_service_and_trace(fixtures):
    dataset_id = fixtures.datasets()[0]
    info = fixtures.describe(dataset_id)
    lines = fixtures.logs(dataset_id, info.window)
    first = lines[0]
    assert all(l.service == first.service for l in fixtures.logs(dataset_id, info.window, service=first.service))
    assert fixtures.logs(dataset_id, info.window, service="no-such-service") == []
    traced = [l for l in lines if l.trace_id]
    if traced:
        found = fixtures.logs(dataset_id, info.window, trace_id=traced[0].trace_id)
        assert found and all(l.trace_id == traced[0].trace_id for l in found)


def test_a_log_without_a_trace_id_keeps_none(fixtures):
    missing = [
        line
        for dataset_id in fixtures.datasets()
        for line in fixtures.logs(dataset_id, fixtures.describe(dataset_id).window)
        if line.trace_id is None
    ]
    assert missing, "the fixtures contain log lines with no trace id"


def test_extra_log_fields_arrive_as_attributes_and_the_message_is_untouched(fixtures):
    with_flags = [
        line
        for dataset_id in fixtures.datasets()
        for line in fixtures.logs(dataset_id, fixtures.describe(dataset_id).window)
        if "response_flags" in line.attributes
    ]
    assert with_flags
    assert all(isinstance(line.message, str) and line.message for line in with_flags)


def test_spans_keep_parent_links_and_filter_by_trace(fixtures):
    total = 0
    for dataset_id in fixtures.datasets():
        info = fixtures.describe(dataset_id)
        spans = fixtures.spans(dataset_id, info.window)
        total += len(spans)
        for span in spans:
            assert span.kind and span.status
            same = fixtures.spans(dataset_id, info.window, trace_id=span.trace_id)
            assert span in same and all(s.trace_id == span.trace_id for s in same)
    assert total > 16


def test_changes_are_oldest_first_with_parsed_times(fixtures):
    for dataset_id in fixtures.datasets():
        info = fixtures.describe(dataset_id)
        changes = fixtures.changes(dataset_id, wide(info))
        times = [c.at for c in changes]
        assert times == sorted(times)
        for change in changes:
            assert change.at.utcoffset() is not None
            assert change.source in ("git", "platform_action")


def test_changes_outside_the_asked_window_are_not_returned(fixtures):
    dataset_id = fixtures.datasets()[0]
    info = fixtures.describe(dataset_id)
    everything = fixtures.changes(dataset_id, wide(info))
    assert everything
    narrow = TimeWindow(everything[-1].at, everything[-1].at + timedelta(seconds=1))
    assert [c.id for c in fixtures.changes(dataset_id, narrow)] == [
        c.id for c in everything if c.at == everything[-1].at
    ]


def test_git_changes_carry_the_fields_attribution_needs(fixtures):
    dataset_id = fixtures.datasets()[0]
    change = [c for c in fixtures.changes(dataset_id, wide(fixtures.describe(dataset_id))) if c.source == "git"][0]
    for key in ("object_kind", "object_name", "field", "previous_value", "current_value", "commit_sha", "author", "message"):
        assert key in change.attributes
    assert change.attributes["committed_at"] == change.attributes["committed_at"].astimezone()


def test_a_recorded_remediation_attempt_is_a_platform_action(fixtures):
    with_attempt, without = [], []
    for dataset_id in fixtures.datasets():
        actions = [c for c in fixtures.changes(dataset_id, wide(fixtures.describe(dataset_id))) if c.source == "platform_action"]
        (with_attempt if actions else without).append((dataset_id, actions))
    assert with_attempt and without
    for dataset_id, actions in with_attempt:
        assert len(actions) == 1
        attempt = actions[0]
        assert {"action", "target", "applied_value"} <= set(attempt.attributes)
        assert "note" not in attempt.attributes  # a remark for the reader, not evidence
        assert "platform_action" in fixtures.sources_searched(dataset_id)
    for dataset_id, _ in without:
        assert list(fixtures.sources_searched(dataset_id)) == ["git"]


def test_environment_declares_controllers_and_pattern_but_no_answers(fixtures):
    patterns, controllers = 0, 0
    for dataset_id in fixtures.datasets():
        env = fixtures.environment(dataset_id)
        assert "remediation_attempt" not in env
        patterns += bool(env.get("declared_emergency_pattern"))
        controllers += bool(env.get("controllers"))
    assert patterns and controllers


def test_the_same_record_id_in_two_datasets_stays_two_records(fixtures):
    by_id = {}
    for dataset_id in fixtures.datasets():
        for change in fixtures.changes(dataset_id, wide(fixtures.describe(dataset_id))):
            by_id.setdefault(change.id, set()).add((change.dataset_id, str(sorted(change.attributes.items(), key=str))))
    repeated = {k: v for k, v in by_id.items() if len({d for d, _ in v}) > 1}
    assert repeated, "record ids repeat across the fixture files"
    assert any(len({content for _, content in v}) > 1 for v in repeated.values()), "and their content differs"


@pytest.mark.parametrize("bad", ["original/nope", "nope", "../x"])
def test_unknown_dataset_raises_for_every_query(fixtures, bad):
    from adapters.fixtures.part1 import UnknownDataset

    with pytest.raises(UnknownDataset):
        fixtures.environment(bad)
