from dataclasses import replace
from datetime import timedelta

import pytest

from config.container import container
from core.attribution.evidence import signals
from core.decision.time_base import TimeBasesDiffer


def test_advanced_snapshot_keeps_reads_at_the_same_cutoff():
    box = container()
    dataset_id = "advanced/scenario-M"
    latest, _ = box.diagnosis_snapshot(dataset_id)
    applied = next(
        change for change in latest.changes
        if change.source == "gitops" and change.attributes.get("revision") == "aa31b78"
    )
    before = applied.at - timedelta(microseconds=1)
    clock_at = box.clock.now()

    early, result = box.diagnosis_snapshot(dataset_id, as_of=before)
    on_sync, _ = box.diagnosis_snapshot(dataset_id, as_of=applied.at)

    assert early.dataset.window.end == early.decision == before
    assert result.report.decision_time == result.time_base.decision_time == before
    assert result.time_base.platform_time == before
    assert box.clock.now() == clock_at
    assert applied.id not in {change.id for change in early.changes}
    assert applied in on_sync.changes
    assert any(change.attributes.get("commit_sha") == "aa31b78" for change in early.changes)
    assert all(at < before for series in early.series for at, _ in series.points)
    assert all(log.timestamp <= before for log in early.logs)
    assert all(span.start + timedelta(milliseconds=span.duration_ms) <= before for span in early.spans)


def test_first_counter_observation_is_a_baseline_for_an_early_diagnosis():
    box = container()
    dataset_id = "advanced/scenario-I"
    first_minute = box.metrics.describe(dataset_id).window.start + timedelta(minutes=1)

    bundle, result = box.diagnosis_snapshot(dataset_id, as_of=first_minute)

    counters = [series for series in bundle.series if series.kind == "counter"]
    assert counters and all(len(series.points) == 1 for series in counters)
    assert result.report.valid == 0
    detected = signals(bundle, canary_dominant_share=1)
    reported = {ref.id for name, refs in detected.items() if name.startswith("counter:") for ref in refs}
    assert reported.isdisjoint(series.id for series in counters)


def test_diagnosis_time_base_is_checked_against_the_bounded_window():
    box = container()
    dataset_id = "advanced/scenario-I"
    window = box.metrics.describe(dataset_id).window

    class FixedClock:
        def now(self):
            return window.end

    mismatched = replace(box, clock=FixedClock())
    with pytest.raises(TimeBasesDiffer):
        mismatched.diagnosis_snapshot(dataset_id, as_of=window.start + timedelta(minutes=1))
