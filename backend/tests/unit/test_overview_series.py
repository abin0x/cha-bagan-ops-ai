"""The overview regroups the indicator's one-minute buckets and never counts a missing one as zero."""
from datetime import datetime, timedelta, timezone
from fractions import Fraction

from core.slo.engine import Bucket, Burn
from core.usecases.overview import RANGES, regroup, slo_status, sparkline, totals

END = datetime(2026, 12, 2, 20, 5, tzinfo=timezone.utc)


def bucket(minutes_before_end, valid, errors):
    rate = Fraction(errors, valid) if valid else None
    return Bucket(start=END - timedelta(minutes=minutes_before_end), valid=valid, errors=errors, excluded=0,
                  error_rate=rate, burn=Burn(None, "ok"))


def test_buckets_are_summed_into_the_range_and_uncovered_ones_stay_empty():
    span, step = RANGES["1h"]
    timeline = [bucket(61, 100, 50), bucket(60, 100, 1), bucket(59, 100, 1), bucket(1, 200, 20)]
    points = regroup(timeline, END, span, step)
    assert len(points) == 12 and step == timedelta(minutes=5)
    assert points[0].start == END - span
    assert (points[0].requests, points[0].failures, points[0].covered) == (200, 2, True)
    assert points[0].error_rate == Fraction(1, 100)
    assert [p.covered for p in points[1:11]] == [False] * 10
    assert all(p.requests is None and p.error_rate is None for p in points[1:11])
    assert (points[11].requests, points[11].failures) == (200, 20)
    assert totals(points) == (400, 22)          # the bucket before the range is left out


def test_a_bucket_holding_only_excluded_rows_is_covered_without_a_rate():
    points = regroup([bucket(3, 0, 0)], END, *RANGES["1h"])
    assert points[-1].covered and points[-1].requests == 0 and points[-1].error_rate is None


def test_bucket_lengths_per_range():
    assert {name: int(span / step) for name, (span, step) in RANGES.items()} == {"1h": 12, "6h": 24, "24h": 24, "72h": 24}


def test_sparkline_keeps_the_last_buckets_with_requests_before_the_cutoff():
    timeline = [bucket(minute, 10, minute % 3) for minute in range(40, 0, -1)] + [bucket(0, 10, 9)]
    rates = sparkline(timeline, END)
    assert len(rates) == 24
    assert rates[-1] == Fraction(1, 10)          # the bucket at the cutoff itself is not before it


def test_status_follows_the_alert_route_then_the_budget_then_the_burn():
    assert slo_status(Fraction(9, 10), "page", Fraction(40)) == "critical"
    assert slo_status(Fraction(0), "none", None) == "critical"
    assert slo_status(Fraction(9, 10), "ticket", Fraction(4)) == "serious"
    assert slo_status(Fraction(9, 10), "none", Fraction(3, 2)) == "warning"
    assert slo_status(Fraction(9, 10), "none", Fraction(1, 2)) == "good"
    assert slo_status(None, "none", None) == "good"
