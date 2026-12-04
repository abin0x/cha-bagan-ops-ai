"""An incident rebuilt from its events equals the one produced live, and an event stream
that could not have happened is rejected instead of giving a wrong incident."""
from dataclasses import replace

import pytest

from core.lifecycle import InvalidEventStream, Status, rebuild
from tests.lifecycle_support import PATHS, drive


def rejected(events):
    with pytest.raises(InvalidEventStream) as caught:
        rebuild(events)
    return caught.value.code


@pytest.fixture(scope="module")
def closed():
    return drive(PATHS["approved, executed, verified, closed"][1])[1]


@pytest.mark.parametrize("name", PATHS)
def test_rebuilding_gives_the_incident_produced_live(name):
    bound, triggers, end = PATHS[name]
    snapshots, events = drive(triggers, bound)
    rebuilt = rebuild(events)
    assert rebuilt == snapshots[-1]
    assert rebuilt.status is Status(end) and rebuilt.version == len(events)


@pytest.mark.parametrize("name", PATHS)
def test_every_prefix_gives_the_incident_as_it_was_at_that_point(name):
    bound, triggers, _ = PATHS[name]
    snapshots, events = drive(triggers, bound)
    for count in range(1, len(events) + 1):
        assert rebuild(events[:count]) == snapshots[count - 1], count


def test_the_same_events_always_rebuild_the_same_incident(closed):
    assert rebuild(closed) == rebuild(list(closed)) == rebuild(iter(closed))


def test_no_events_and_a_stream_without_an_opening_are_rejected(closed):
    assert rejected([]) == "EMPTY"
    assert rejected(closed[1:]) == "NOT_OPENED"


def test_a_second_opening_is_rejected(closed):
    assert rejected([closed[0], closed[0]]) == "NOT_A_TRANSITION"


def test_sequence_gaps_repeats_and_swaps_are_rejected(closed):
    assert rejected(closed[:3] + closed[4:]) == "OUT_OF_SEQUENCE"
    assert rejected(closed[:3] + [closed[2]] + closed[3:]) == "OUT_OF_SEQUENCE"
    assert rejected(closed[:2] + [closed[3], closed[2]] + closed[4:]) == "OUT_OF_SEQUENCE"
    assert rejected([replace(closed[0], sequence=2)]) == "OUT_OF_SEQUENCE"


def test_an_event_of_another_incident_is_rejected(closed):
    foreign = replace(closed[2], incident_id="INC-SYNTHETIC-2")
    assert rejected(closed[:2] + [foreign] + closed[3:]) == "OTHER_INCIDENT"


def test_a_move_the_table_does_not_allow_is_rejected(closed):
    jump = replace(closed[1], to_status="RESOLVED", trigger="close")
    assert rejected([closed[0], jump]) == "TRANSITION_NOT_ALLOWED"
    wrong_target = replace(closed[1], to_status="PLANNING")
    assert rejected([closed[0], wrong_target]) == "TRANSITION_NOT_ALLOWED"
    wrong_source = replace(closed[1], from_status="ESCALATED", trigger="resume", to_status="PLANNING")
    assert rejected([closed[0], wrong_source]) == "TRANSITION_NOT_ALLOWED"
    unknown = replace(closed[1], trigger="teleport")
    assert rejected([closed[0], unknown]) == "TRANSITION_NOT_ALLOWED"
    assert rejected([replace(closed[0], status="RESOLVED")]) == "TRANSITION_NOT_ALLOWED"


def test_a_closure_with_no_recorded_recovery_is_rejected(closed):
    without_recovery = closed[:-2] + [replace(closed[-1], sequence=closed[-1].sequence - 1)]
    assert rejected(without_recovery) == "TRANSITION_NOT_ALLOWED"


def test_a_retry_beyond_the_bound_is_rejected():
    _, events = drive(PATHS["verification fails past the bound"][1])
    forged = replace(events[-1], to_status="PLANNING")
    assert rejected(events[:-1] + [forged]) == "TRANSITION_NOT_ALLOWED"


def test_an_escalation_with_no_reason_is_rejected():
    _, events = drive(PATHS["escalated from planning"][1])
    assert rejected(events[:-1] + [replace(events[-1], reason="")]) == "REASON_MISSING"
