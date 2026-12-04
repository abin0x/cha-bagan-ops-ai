"""Arithmetic over sampled series: increases of cumulative counters, with counter resets
and missing scrapes handled the same way everywhere.

    reset    a counter that goes down has restarted; the new value is the increase
    gap      a missing sample is "no data" for that step. It is never read as zero and
             never as an error. The first sample after a gap carries the whole increase
             since the last sample before it.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Sequence, Tuple

from core.domain.telemetry import MetricSeries

Number = float


@dataclass(frozen=True)
class Increase:
    at: datetime
    value: Optional[Number]   # None: no data for this step
    reset: bool = False


def increases(series: MetricSeries) -> List[Increase]:
    """Per-sample increase of a cumulative counter. The first sample has nothing to be
    compared with, so it is "no data"."""
    found: List[Increase] = []
    previous: Optional[Number] = None
    for at, value in series.points:
        if value is None:
            found.append(Increase(at, None))
            continue
        if previous is None:
            found.append(Increase(at, None))
        elif value < previous:
            found.append(Increase(at, value, reset=True))
        else:
            found.append(Increase(at, value - previous))
        previous = value
    return found


@dataclass(frozen=True)
class Activity:
    """What one series did inside a window, and how that compares with before it."""

    total: Number                    # counter: increase in the window; gauge: highest value
    baseline_rate: Optional[Number]  # per step, before the window; None when there is no "before"
    window_rate: Number              # per step, inside the window
    first_seen: Optional[datetime]   # first step in the window with activity
    last_seen: Optional[datetime]
    has_history: bool                # False for a single total with no samples over time
    no_data_steps: int = 0
    resets: int = 0


def activity(series: MetricSeries, start: datetime, end: datetime) -> Activity:
    """Activity in [start, end). A `window_total` series is one number for its window."""
    if series.kind == "window_total" or len(series.points) < 2:
        value = series.points[-1][1] if series.points else None
        return Activity(value or 0, None, value or 0, None, None, False)
    if series.kind == "gauge":
        steps = [Increase(at, value) for at, value in series.points]
    else:
        steps = increases(series)
    inside = [s for s in steps if start <= s.at < end]
    before = [s.value for s in steps if s.at < start and s.value is not None]
    live = [s for s in inside if s.value]
    known = [s.value for s in inside if s.value is not None]
    if series.kind == "gauge":
        total = max(known) if known else 0
        baseline = max(before) if before else None
        rate = total
    else:
        total = sum(known)
        baseline = sum(before) / len(before) if before else None
        rate = total / len(known) if known else 0
    return Activity(
        total, baseline, rate, live[0].at if live else None, live[-1].at if live else None, True,
        sum(1 for s in inside if s.value is None), sum(1 for s in inside if s.reset),
    )


def rose(found: Activity, minimum: Number, factor: Number) -> bool:
    """True when the series shows something that was not already its normal level.
    Without history, any activity counts. With history, the window must reach `minimum`
    and stand `factor` times above the level before it."""
    if not found.has_history:
        return found.total > 0
    if found.total <= 0 or found.total < minimum:
        return False
    if not found.baseline_rate:
        return True
    return found.window_rate >= factor * found.baseline_rate


def summed(parts: Sequence[MetricSeries]) -> Dict[datetime, Tuple[Optional[Number], bool]]:
    """Sum of the per-step increases of several counters. A step is "no data" when any
    part has none."""
    total: Dict[datetime, Tuple[Optional[Number], bool]] = {}
    for series in parts:
        for step in increases(series):
            have = total.get(step.at)
            if have is None:
                total[step.at] = (step.value, step.reset)
            elif have[0] is None or step.value is None:
                total[step.at] = (None, have[1] or step.reset)
            else:
                total[step.at] = (have[0] + step.value, have[1] or step.reset)
    return total
