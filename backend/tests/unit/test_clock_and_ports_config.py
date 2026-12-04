from datetime import datetime, timedelta, timezone

import pytest

from adapters.clock.clocks import FixtureClock, SystemClock
from adapters.config.ports_file import ConfigError, parse_ports

BST = timezone(timedelta(hours=6))
VALID = {
    "clock": {"adapter": "system"},
    "audit_store": {"adapter": "postgres"},
    "metrics_query": {"adapter": "fixture", "root": "fixtures"},
    "reasoning": {"adapter": "rules"},
}


def test_fixture_clock_stays_where_it_is_put():
    at = datetime(2026, 12, 3, 2, 5, tzinfo=BST)
    clock = FixtureClock(at)
    assert clock.now() == at
    assert clock.now() == at


def test_fixture_clock_advances_but_never_backwards():
    clock = FixtureClock(datetime(2026, 12, 3, 2, 0, tzinfo=BST))
    assert clock.advance(timedelta(minutes=5)) == datetime(2026, 12, 3, 2, 5, tzinfo=BST)
    with pytest.raises(ValueError):
        clock.advance(timedelta(seconds=-1))


def test_fixture_clock_rejects_naive_time():
    with pytest.raises(ValueError):
        FixtureClock(datetime(2026, 12, 3, 2, 5))


def test_system_clock_is_timezone_aware():
    assert SystemClock().now().utcoffset() == timedelta(0)


def test_valid_ports_config():
    ports = parse_ports(VALID)
    assert (ports.clock, ports.audit_store, ports.clock_at) == ("system", "postgres", None)


def test_phase_two_config_defaults_to_rules_reasoning():
    ports = parse_ports({key: value for key, value in VALID.items() if key != "reasoning"})
    assert ports.reasoning == "rules"
    assert ports.allowed_actions == ("escalate",)


def test_fixture_clock_config_needs_offset_aware_time():
    ok = parse_ports({**VALID, "clock": {"adapter": "fixture", "at": "2026-12-03T02:05:00+06:00"}})
    assert ok.clock_at == datetime(2026, 12, 3, 2, 5, tzinfo=BST)
    with pytest.raises(ConfigError):
        parse_ports({**VALID, "clock": {"adapter": "fixture"}})
    with pytest.raises(ConfigError):
        parse_ports({**VALID, "clock": {"adapter": "fixture", "at": "2026-12-03T02:05:00"}})


@pytest.mark.parametrize(
    "broken",
    [
        {**VALID, "clock": {"adapter": "sundial"}},
        {"clock": {"adapter": "system"}, "metrics_query": {"adapter": "fixture"}, "reasoning": {"adapter": "rules"}},
        {**VALID, "reasoning": {"adapter": "oracle"}},
        {**VALID, "metrics_query": {"adapter": "crystal-ball"}},
        {**VALID, "telepathy": {"adapter": "x"}},
        ["not", "a", "mapping"],
    ],
)
def test_unknown_or_missing_adapters_are_rejected(broken):
    with pytest.raises(ConfigError):
        parse_ports(broken)


def test_the_shipped_configuration_uses_the_replay_clock():
    from pathlib import Path

    from adapters.config.ports_file import load_ports

    ports = load_ports(Path(__file__).resolve().parents[2] / "config" / "ports.yaml")
    assert ports.clock == "fixture"
    assert ports.max_clock_skew == timedelta(seconds=300)


def test_clock_skew_must_be_a_non_negative_number():
    with pytest.raises(ConfigError):
        parse_ports({**VALID, "clock": {"adapter": "system", "max_skew_seconds": -1}})
    with pytest.raises(ConfigError):
        parse_ports({**VALID, "clock": {"adapter": "system", "max_skew_seconds": "soon"}})
