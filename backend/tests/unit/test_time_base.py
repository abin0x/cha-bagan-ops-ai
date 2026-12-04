"""The platform decides on the dataset's time, and refuses when its own clock disagrees.

A change that is minutes old in the data looks a day old to a laptop clock; a platform
that trusted the laptop would treat a fresh human change as old and act on its own.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from adapters.clock.clocks import FixtureClock, SystemClock
from adapters.fixtures.part1 import Part1Fixtures
from core.decision.time_base import TimeBasesDiffer, establish_time_base
from core.domain.dataset import DatasetInfo
from core.domain.telemetry import TimeWindow

BST = timezone(timedelta(hours=6))
ROOT = Path(__file__).resolve().parents[2] / "fixtures"
SKEW = timedelta(minutes=5)


def info(start, end, decision=None):
    return DatasetInfo("d", TimeWindow(start, end), decision)


START = datetime(2026, 12, 3, 2, 0, tzinfo=BST)
END = datetime(2026, 12, 3, 2, 5, tzinfo=BST)


def test_decision_time_is_the_declared_one_when_present():
    declared = datetime(2026, 12, 3, 2, 4, tzinfo=BST)
    assert info(START, END, declared).decision_time == declared


def test_decision_time_falls_back_to_the_window_end():
    assert info(START, END).decision_time == END


def test_fixture_declares_its_decision_time_or_leaves_it_to_the_window():
    source = Part1Fixtures(ROOT)
    declared = [source.info(i) for i in source.dataset_ids() if source.info(i).declared_decision_time]
    undeclared = [source.info(i) for i in source.dataset_ids() if not source.info(i).declared_decision_time]
    assert declared and undeclared, "the fixtures contain both kinds"
    for item in declared:
        assert item.decision_time == item.declared_decision_time
    for item in undeclared:
        assert item.decision_time == item.window.end


def test_time_base_is_accepted_when_the_clock_stands_in_the_data():
    base = establish_time_base(FixtureClock(END).now(), info(START, END), SKEW)
    assert base.decision_time == END
    assert base.skew == timedelta(0)


def test_a_replay_position_inside_the_window_is_accepted():
    base = establish_time_base(START + timedelta(minutes=2), info(START, END), SKEW)
    assert base.decision_time == END


@pytest.mark.parametrize("offset", [timedelta(minutes=5, seconds=1), timedelta(days=1), timedelta(days=400)])
def test_a_clock_after_the_data_is_refused(offset):
    with pytest.raises(TimeBasesDiffer) as refusal:
        establish_time_base(END + offset, info(START, END), SKEW)
    assert refusal.value.code == "time_bases_differ"
    assert "time bases differ" in str(refusal.value)


def test_a_clock_before_the_data_is_refused():
    with pytest.raises(TimeBasesDiffer):
        establish_time_base(START - timedelta(minutes=6), info(START, END), SKEW)


def test_the_edge_of_the_tolerance_is_accepted():
    assert establish_time_base(END + SKEW, info(START, END), SKEW).skew == SKEW


def test_other_offsets_are_compared_as_instants():
    utc_now = datetime(2026, 12, 2, 20, 5, tzinfo=timezone.utc)  # the same instant as 02:05+06:00
    assert establish_time_base(utc_now, info(START, END), SKEW).skew == timedelta(0)


def _dataset_with_a_recent_human_change(source):
    """A dataset that names its human principals and has a change by one of them."""
    for dataset_id in source.dataset_ids():
        if source.raw_context(dataset_id).get("human_principals"):
            return dataset_id
    raise AssertionError("no fixture declares human principals")


def test_system_clock_on_a_fixture_never_allows_an_automatic_rollback():
    source = Part1Fixtures(ROOT)
    dataset = source.info(_dataset_with_a_recent_human_change(source))
    with pytest.raises(TimeBasesDiffer) as refusal:
        establish_time_base(SystemClock().now(), dataset, SKEW)
    assert refusal.value.allows_automatic_action is False
    assert refusal.value.platform_time.year >= 2026
    assert refusal.value.decision_time == dataset.decision_time


def test_fixture_clock_on_the_same_dataset_is_accepted():
    source = Part1Fixtures(ROOT)
    dataset = source.info(_dataset_with_a_recent_human_change(source))
    clock = FixtureClock(dataset.decision_time)
    assert establish_time_base(clock.now(), dataset, SKEW).decision_time == dataset.decision_time
