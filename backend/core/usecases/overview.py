"""The overview's error series: the indicator's timeline regrouped into the buckets of a range.

The timeline holds one-minute buckets of the same rows and exclusions as the indicator. A
range is read back from the evidence cutoff. A bucket with no row is not covered; it is
never counted as zero traffic.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Optional, Sequence, Tuple

from core.slo.engine import Bucket

# range -> (span read back from the cutoff, bucket length)
RANGES = {
    "1h": (timedelta(hours=1), timedelta(minutes=5)),
    "6h": (timedelta(hours=6), timedelta(minutes=15)),
    "24h": (timedelta(hours=24), timedelta(hours=1)),
    "72h": (timedelta(hours=72), timedelta(hours=3)),
}
SPARKLINE_POINTS = 24


@dataclass(frozen=True)
class Point:
    start: datetime
    requests: Optional[int]
    failures: Optional[int]
    covered: bool

    @property
    def error_rate(self) -> Optional[Fraction]:
        return Fraction(self.failures, self.requests) if self.covered and self.requests else None


def regroup(timeline: Sequence[Bucket], end: datetime, span: timedelta, step: timedelta) -> Tuple[Point, ...]:
    """Buckets of `step` covering [end - span, end), oldest first."""
    start = end - span
    count = int(span / step)
    sums = [[0, 0, False] for _ in range(count)]
    for bucket in timeline:
        if not start <= bucket.start < end:
            continue
        cell = sums[int((bucket.start - start) / step)]
        cell[0] += bucket.valid
        cell[1] += bucket.errors
        cell[2] = True
    return tuple(
        Point(start + index * step, valid if covered else None, errors if covered else None, covered)
        for index, (valid, errors, covered) in enumerate(sums)
    )


def totals(points: Sequence[Point]) -> Tuple[int, int]:
    return sum(p.requests or 0 for p in points), sum(p.failures or 0 for p in points)


def sparkline(timeline: Sequence[Bucket], end: datetime) -> Tuple[Fraction, ...]:
    """The error rate of the last one-minute buckets before `end` that carried requests."""
    rates = [b.error_rate for b in timeline if b.start < end and b.error_rate is not None]
    return tuple(rates[-SPARKLINE_POINTS:])


def slo_status(remaining: Optional[Fraction], route: str, burn: Optional[Fraction]) -> str:
    """good | warning | serious | critical, from the budget left and the alert route."""
    if route == "page" or (remaining is not None and remaining <= 0):
        return "critical"
    if route == "ticket":
        return "serious"
    if burn is not None and burn > 1:
        return "warning"
    return "good"
