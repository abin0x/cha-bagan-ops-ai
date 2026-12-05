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


def _window_verdict(counts, objective):
    if not isinstance(counts, dict):
        return "insufficient-coverage"
    eligible, failed, overflow = (counts.get(key) for key in ("eligible", "failed", "overflow"))
    if (any(type(item) is not int for item in (eligible, failed, overflow))
            or eligible < MIN_ELIGIBLE or not 0 <= failed <= eligible or not 0 <= overflow <= eligible):
        return "insufficient-coverage"
    return "unhealthy" if failed > eligible * (1 - objective) else "holding"


def verify_recovery(impact, scope, applied, samples, now, *, merchants=(), merchant_policies=None):
    """Five consecutive, covered minute windows at the original SLO and scope."""
    targets = [("service", scope)] + [("merchant", item) for item in sorted(set(merchants))]
    merchant_policies = merchant_policies or {}
    scopes = []
    for kind, name in targets:
        policy = merchant_policies.get(name, {}) if kind == "merchant" else {}
        scopes.append({"kind": kind, "name": name, "status": "waiting-for-samples", "eligible": None, "failed": None,
                       "objective": str(policy.get("objective", impact["objective"])),
                       "min_eligible_window": max(HOLD_MINUTES * MIN_ELIGIBLE, policy.get("min_eligible", 0))})
    result = {
        "status": "waiting-for-samples", "required": HOLD_MINUTES, "consecutive_healthy": 0,
        "samples": [], "proof": [], "budget": None, "scopes": scopes, "failed_scopes": [],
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
    exposures = {name: [] for name in merchants}
    previous = None
    for end, (begin, sample) in sorted(intervals.items()):
        if previous is not None and begin != previous:
            streak.clear()
            for history in exposures.values():
                history.clear()
        previous = end
        seen.append(sample)
        observed_merchants = sample.get("merchants", {})
        if not isinstance(observed_merchants, dict):
            observed_merchants = {}
        for item in scopes:
            counts = sample if item["kind"] == "service" else observed_merchants.get(item["name"])
            counts = counts if isinstance(counts, dict) else {}
            status = _window_verdict(counts, Decimal(item["objective"])) if end not in conflicts else "insufficient-coverage"
            if item["kind"] == "merchant" and status != "insufficient-coverage":
                # A cohort must be a subset of the same eligible workload.
                if (_window_verdict(sample, objective) == "insufficient-coverage"
                        or counts["eligible"] > sample["eligible"] or counts["failed"] > sample["failed"]
                        or counts["eligible"] - counts["failed"] > sample["eligible"] - sample["failed"]):
                    status = "insufficient-coverage"
            item.update(status=status, eligible=counts.get("eligible"), failed=counts.get("failed"),
                        window_end=sample["window_end"])
        measured_merchants = [item for item in scopes[1:] if item["status"] != "insufficient-coverage"]
        if measured_merchants and (
                sum(item["failed"] for item in measured_merchants) > sample["failed"]
                or sum(item["eligible"] - item["failed"] for item in measured_merchants) > sample["eligible"] - sample["failed"]):
            for item in measured_merchants:
                item["status"] = "insufficient-coverage"
        for item in scopes[1:]:
            history = exposures[item["name"]]
            if item["status"] == "insufficient-coverage":
                history.clear()
                continue
            history.append(item["eligible"])
            del history[:-HOLD_MINUTES]
            minimum = merchant_policies.get(item["name"], {}).get("min_eligible", MIN_ELIGIBLE)
            if item["status"] == "unhealthy" and sum(history) < minimum:
                item["status"] = "insufficient-coverage"
        result["failed_scopes"] = [item["name"] for item in scopes if item["status"] == "unhealthy"]
        if result["failed_scopes"]:
            result["status"] = "unhealthy"
            streak.clear()
        elif any(item["status"] == "insufficient-coverage" for item in scopes):
            result["status"] = "insufficient-coverage"
            streak.clear()
        else:
            result["status"] = "holding"
            streak.append(sample)

    if now - (previous or start) >= MINUTE + CONTROLLER_GRACE:
        result["status"] = "missing-sample"
        result["failed_scopes"] = []
        for item in scopes:
            item["status"] = "missing-sample"
        streak.clear()
    result.update(samples=seen[-15:], consecutive_healthy=len(streak))
    if len(streak) < HOLD_MINUTES:
        return result

    def below_exposure(window):
        return [item for item in scopes[1:] if sum(sample["merchants"][item["name"]]["eligible"] for sample in window)
                < item["min_eligible_window"]]

    sparse = below_exposure(streak[-HOLD_MINUTES:])
    if sparse:
        for item in sparse:
            item["status"] = "insufficient-coverage"
        return {**result, "status": "insufficient-coverage"}
    # Keep H3 bound to the first completed proof while all subsequent holds remain covered.
    proof = streak[-HOLD_MINUTES:]
    for offset in range(len(streak) - HOLD_MINUTES - 1, -1, -1):
        earlier = streak[offset:offset + HOLD_MINUTES]
        if below_exposure(earlier):
            break
        proof = earlier
    for item in scopes:
        item["status"] = "verified"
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
