from datetime import datetime, timedelta, timezone

import pytest

from core.domain.actions import ActionCommand
from core.domain.events import NewEvent
from core.domain.telemetry import TimeWindow

BST = timezone(timedelta(hours=6))


def test_event_rejects_naive_timestamp():
    with pytest.raises(ValueError):
        NewEvent(type="incident_detected", actor="platform", occurred_at=datetime(2026, 12, 3, 2, 5))


def test_event_requires_type_and_actor():
    now = datetime(2026, 12, 3, 2, 5, tzinfo=BST)
    with pytest.raises(ValueError):
        NewEvent(type="", actor="platform", occurred_at=now)
    with pytest.raises(ValueError):
        NewEvent(type="incident_detected", actor="", occurred_at=now)


def test_window_compares_across_offsets():
    start = datetime(2026, 12, 3, 2, 0, tzinfo=BST)
    window = TimeWindow(start, start + timedelta(minutes=5))
    same_moment_utc = datetime(2026, 12, 2, 20, 1, tzinfo=timezone.utc)
    assert window.contains(same_moment_utc)
    assert not window.contains(window.end)


def test_window_rejects_reversed_bounds():
    start = datetime(2026, 12, 3, 2, 0, tzinfo=BST)
    with pytest.raises(ValueError):
        TimeWindow(start, start - timedelta(seconds=1))


def test_action_needs_idempotency_key():
    with pytest.raises(ValueError):
        ActionCommand(action="roll_back", target="DestinationRule/x", idempotency_key="")
