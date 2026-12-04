"""Every decision starts here: agree on what "now" means, or refuse to decide.

The age of a change, the burn windows and every guard are measured from the dataset's
decision time. The platform clock is only checked against it. When the two are far
apart (a wall clock over replayed telemetry, or a replay clock over live data) any age
computed from the clock would be wrong, so the platform refuses instead of guessing.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from core.domain.dataset import DatasetInfo
from core.domain.events import require_aware


@dataclass(frozen=True)
class TimeBase:
    """Proof that the clock and the telemetry agree. Decisions take one of these."""

    dataset_id: str
    decision_time: datetime
    platform_time: datetime
    skew: timedelta


class DecisionRefused(Exception):
    """The platform will not decide. Nothing automatic may follow a refusal."""

    code = "refused"
    allows_automatic_action = False


class TimeBasesDiffer(DecisionRefused):
    code = "time_bases_differ"

    def __init__(self, dataset: DatasetInfo, platform_time: datetime, max_skew: timedelta) -> None:
        self.dataset_id = dataset.dataset_id
        self.platform_time = platform_time
        self.decision_time = dataset.decision_time
        self.window = dataset.window
        self.max_skew = max_skew
        super().__init__(
            f"time bases differ: the platform clock reads {platform_time.isoformat()} but the telemetry "
            f"covers {dataset.window.start.isoformat()} to {dataset.window.end.isoformat()} "
            f"(allowed difference {int(max_skew.total_seconds())} s). No decision is made."
        )


def establish_time_base(platform_now: datetime, dataset: DatasetInfo, max_skew: timedelta) -> TimeBase:
    """Accept the clock when it stands inside the telemetry (a replay in progress) or
    within `max_skew` of its edges; otherwise raise TimeBasesDiffer."""
    require_aware(platform_now, "platform_now")
    earliest = dataset.window.start - max_skew
    latest = max(dataset.window.end, dataset.decision_time) + max_skew
    if not (earliest <= platform_now <= latest):
        raise TimeBasesDiffer(dataset, platform_now, max_skew)
    skew = platform_now - dataset.decision_time
    return TimeBase(dataset.dataset_id, dataset.decision_time, platform_now, max(skew, timedelta(0)))
