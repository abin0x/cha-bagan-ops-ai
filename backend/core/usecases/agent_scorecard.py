"""Read-only projections of worker receipts. Reservations never enter measured usage."""
from decimal import Decimal


def _count(value):
    return value if type(value) is int and value >= 0 else None


def attempt_rows(history):
    attempts = {}
    for event in history:
        kind, payload = event["type"], event["payload"]
        if kind == "model_not_dispatched":
            attempts.pop((payload.get("job"), payload.get("attempt")), None)
            continue
        if kind not in {"reasoning_started", "model_attempt_receipt", "reasoning_finished",
                        "reasoning_failed", "reasoning_result_discarded", "reasoning_queued"}:
            continue
        key = payload.get("job"), payload.get("attempt")
        if None in key or payload.get("adapter") == "rules":
            continue
        provider = payload.get("provider") or (payload.get("result") or {}).get("provider") or {}
        if provider.get("adapter") == "rules":
            continue
        if kind != "reasoning_started" and kind != "model_attempt_receipt" and key not in attempts:
            continue
        if payload.get("error_code") == "provider_not_configured" and not attempts.get(key, {}).get("has_receipt"):
            attempts.pop(key, None)
            continue
        row = attempts.setdefault(key, {"job": key[0], "attempt": key[1], "stage": event["actor"],
                                        "verdict": "unreconciled", "provider": {}, "lookup_id": None})
        if row.get("has_receipt"):
            continue
        if kind == "reasoning_started":
            row.update(stage=payload.get("stage") or event["actor"], lookup_id=payload.get("lookup_id"),
                       revision=payload.get("input_revision"), reserved_tokens=payload.get("reserved_tokens"))
            continue
        row.update(verdict=payload.get("verdict") or payload.get("error_code") or kind,
                   result_status=payload.get("result_status"),
                   stage=payload.get("stage") or row["stage"], provider=provider,
                   model=provider.get("model") or payload.get("model"), elapsed_ms=payload.get("elapsed_ms"),
                   lookup_id=payload.get("lookup_id") or row["lookup_id"],
                   evidence_digest=payload.get("evidence_digest"), has_receipt=kind == "model_attempt_receipt",
                   delivered_lesson_ids=payload.get("delivered_lesson_ids", []))
    for row in attempts.values():
        provider = row.pop("provider")
        inputs, outputs = _count(provider.get("input_tokens")), _count(provider.get("output_tokens"))
        status = provider.get("usage_status")
        # Earlier adapters substituted zero for absent metering. Legacy zeroes cannot certify a free call.
        if status not in {"measured", "partial", "unknown"}:
            status = "measured" if inputs is not None and outputs is not None and inputs + outputs > 0 else "unknown"
        if status == "unknown":
            inputs = outputs = None
        if status == "measured" and (inputs is None or outputs is None):
            status = "partial" if inputs is not None or outputs is not None else "unknown"
        row.update(usage_status=status, input_tokens=inputs, output_tokens=outputs,
                   known_tokens=(inputs or 0) + (outputs or 0),
                   cached_input_tokens=_count(provider.get("cached_input_tokens")),
                   service_tier=provider.get("service_tier"), adapter=provider.get("adapter"))
    return list(attempts.values())


def incident_scorecard(history):
    attempts = attempt_rows(history)
    verified = False
    for event in history:
        kind, payload = event["type"], event["payload"]
        if kind == "controlled_recovery_measured":
            observation = payload.get("verification") or {}
            verified = observation.get("status") == "verified" and bool(observation.get("digest"))
        elif kind in {"controlled_application_observed", "controlled_recovery_failed", "investigation_reopened"}:
            verified = False
        elif kind == "h3_closed":
            verified = bool(payload.get("verification_digest"))
    report = summarize([{"attempts": attempts, "verified": verified}])
    return {**report, "attempts": attempts, "verified": verified}


def _cost(row, prices):
    if row["usage_status"] != "measured" or row.get("adapter") != "openai":
        return None
    rates = prices.get("models", {}).get(row.get("model"), {}).get(row.get("service_tier"))
    if rates is None:
        return None
    normal, cached, output = (Decimal(str(rates[key])) for key in ("input", "cached_input", "output"))
    if any(not n.is_finite() or n < 0 for n in (normal, cached, output)):
        raise ValueError("Rates must be finite and nonnegative.")
    count = row["cached_input_tokens"]
    if count is None and normal != cached:
        return None
    count = count or 0
    if count > row["input_tokens"]:
        return None
    return ((row["input_tokens"] - count) * normal + count * cached + row["output_tokens"] * output) / 1000000


def summarize(runs, prices=None):
    """One element per distinct assigned incident, including incidents with zero attempts."""
    rows = [attempt for run in runs for attempt in run["attempts"]]
    successes = sum(bool(run["verified"]) for run in runs)
    measured = sum(row["usage_status"] == "measured" for row in rows)
    tokens = sum(row["known_tokens"] for row in rows)
    complete = measured == len(rows)
    report = {"incidents": len(runs), "verified_recoveries": successes, "model_attempts": len(rows),
              "measured_attempts": measured, "metering_complete": complete, "known_tokens": tokens,
              "tokens_per_verified_recovery": tokens / successes if successes and complete else None,
              "tokens_per_recovery_lower_bound": tokens / successes if successes and not complete else None}
    if prices is not None:
        if not prices.get("version") or prices.get("currency") != "USD":
            raise ValueError("The USD rate card needs a version.")
        costs = [_cost(row, prices) for row in rows]
        known_cost = sum((cost for cost in costs if cost is not None), Decimal(0))
        report.update(price_version=prices["version"], priced_attempts=sum(cost is not None for cost in costs),
                      known_usd=str(known_cost),
                      usd_per_verified_recovery=(str(known_cost / successes)
                                                 if successes and None not in costs else None))
    return report
