"""Verify the original customer scope after a separately observed application."""
from datetime import datetime, timedelta
from decimal import Decimal


HOLD_MINUTES = 5
MINUTE = timedelta(minutes=1)
MIN_ELIGIBLE = 100
CONTROLLER_GRACE = timedelta(seconds=5)


def _time(value):
    try:
        moment = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    return moment if moment.utcoffset() is not None else None


def verify_recovery(impact, scope, applied, samples, now):
    """Five consecutive, covered minute windows at the original SLO and scope."""
    result = {
        "status": "waiting-for-samples", "required": HOLD_MINUTES, "consecutive_healthy": 0,
        "samples": [], "proof": [], "budget": None,
    }
    start = _time(applied.get("observed_at"))
    if not start or not applied.get("revision") or applied.get("cause_removed") is not True:
        return {**result, "status": "cause-present"}

    objective = Decimal(str(impact["objective"]))
    intervals = {}
    conflicts = set()
    for sample in samples:
        if sample.get("revision") != applied["revision"] or sample.get("scope") != scope:
            continue
        begin = _time(sample.get("window_start"))
        end = _time(sample.get("window_end"))
        if begin is None or end is None or begin < start or end > now or end - begin != MINUTE:
            continue
        if end in intervals and intervals[end][1] != sample:
            conflicts.add(end)
        intervals[end] = (begin, sample)

    streak = []
    seen = []
    previous = None
    for end, (begin, sample) in sorted(intervals.items()):
        if previous is not None and begin != previous:
            streak.clear()
        previous = end
        seen.append(sample)
        eligible, failed, overflow = (sample.get(key) for key in ("eligible", "failed", "overflow"))
        if (end in conflicts or any(type(item) is not int for item in (eligible, failed, overflow))
                or eligible < MIN_ELIGIBLE or not 0 <= failed <= eligible or overflow < 0):
            result["status"] = "insufficient-coverage"
            streak.clear()
        elif failed > eligible * (1 - objective):
            result["status"] = "unhealthy"
            streak.clear()
        else:
            result["status"] = "holding"
            streak.append(sample)

    if now - (previous or start) >= MINUTE + CONTROLLER_GRACE:
        result["status"] = "missing-sample"
        streak.clear()
    result.update(samples=seen[-15:], consecutive_healthy=len(streak))
    if len(streak) < HOLD_MINUTES:
        return result

    proof = streak[:HOLD_MINUTES]
    post_eligible = sum(sample["eligible"] for sample in proof)
    result.update(status="verified", proof=proof, budget={
        "objective": str(objective),
        "original_failed": impact["failed"],
        "original_eligible": impact["eligible"],
        "post_failed": sum(sample["failed"] for sample in proof),
        "post_eligible": post_eligible,
        "post_budget_allowed": str(post_eligible * (1 - objective)),
        "monthly_budget_status": "unavailable: controlled observations cover only the recorded windows",
    })
    return result
