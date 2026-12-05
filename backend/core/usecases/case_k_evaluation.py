"""Evidence rubric for the two fixed Case K investigations. Never passed to the models."""
import re

from core.usecases.agent_scorecard import attempt_rows


MEASUREMENT = "rejections_by_flag_and_config"
FLAG = "ledger.strict-idempotency"
CASE_K_RUBRIC = "case-k-flag-comparison-v1"
_GROUPS = {(flag, config) for flag in ("off", "on") for config in ("old", "new")}


def _published_id(value, pattern):
    if isinstance(value, str) and not value.lower().startswith("sk-") and re.fullmatch(pattern, value):
        return value
    return None


def _model_attempts(history, hosted):
    receipts = {(p["job"], p["attempt"]): p for e in history if e["type"] == "model_attempt_receipt"
                for p in [e["payload"]]}
    attempts = []
    for row in attempt_rows(history):
        receipt = receipts.get((row["job"], row["attempt"]), {})
        provider = receipt.get("provider") or {}
        report_usage = hosted and provider.get("adapter") == "openai"
        attempts.append({
            "stage": row["stage"], "verdict": row["verdict"], "status": row.get("result_status"),
            "model": _published_id(row.get("model"), r"[A-Za-z0-9][A-Za-z0-9:._/-]{0,150}"),
            "response_id": _published_id(provider.get("response_id"), r"resp_[A-Za-z0-9_-]{1,200}") if report_usage else None,
            "request_id": _published_id(provider.get("request_id"), r"req_[A-Za-z0-9_-]{1,200}") if report_usage else None,
            "elapsed_ms": row.get("elapsed_ms"), "evidence_digest": row.get("evidence_digest"),
            "usage_status": row["usage_status"] if report_usage else "unreported",
            "input_tokens": row["input_tokens"] if report_usage else None,
            "output_tokens": row["output_tokens"] if report_usage else None,
        })
    return attempts


def _cohorts(rows, selected, citations):
    groups = []
    for row in rows:
        if row.get("name") != "ledger_rejections_by_treatment" or row["id"] not in selected:
            continue
        group = (row.get("flag"), row.get("config"))
        if (group not in _GROUPS or row.get("source") != "controlled-supplement"
                or row.get("flag_object") != FLAG or row.get("config_object") != "ledger-limits"):
            continue
        groups.append({"flag": group[0], "config": group[1], "eligible": row.get("eligible"),
                       "failed": row.get("failed"), "cited_by_sol": row["id"] in citations,
                       "evidence_id": _published_id(row["id"], r"cohort:[a-f0-9]{64}:(?:off|on):(?:old|new)")})
    return groups


def grade_case_k_leg(detail, *, supplemented, initial_digest, transport):
    """Project a scoped worker detail response into a shareable, independently scored run."""
    hosted = transport == "hosted"
    history = detail["history"]
    attempts = _model_attempts(history, hosted)
    events = [e["payload"] for e in history if e["type"] == "measurement_completed"]
    measurement = events[0] if len(events) == 1 else {}
    selected = measurement.get("evidence_ids", [])
    finding = detail.get("finding") or {}
    citations = set(finding.get("evidence_ids", []))
    rows = detail["evidence"]
    groups = _cohorts(rows, selected, citations)
    admission = detail.get("admission") or {}
    planner_jobs = [job for job in detail.get("jobs", []) if job["task"] == "planner"]
    digest = detail["evidence_digest"]
    stages = [row["stage"] for row in attempts]
    actual_status = [row["status"] for row in attempts]
    pred_a = measurement.get("prediction_a", "").strip()
    pred_b = measurement.get("prediction_b", "").strip()
    checks = {
        "case_k": detail.get("dataset_id") == "advanced/scenario-K",
        "one_luna_then_one_sol": stages == ["luna", "sol"],
        "both_responses_valid": len(attempts) == 2 and all(row["verdict"] == "valid" for row in attempts),
        "measurement_chosen_by_luna": (
            actual_status[:1] == ["needs_evidence"] and len(events) == 1 and measurement.get("query") == MEASUREMENT
            and bool(pred_a and pred_b and pred_a != pred_b)
        ),
        "same_scope_and_cutoff": (
            bool(measurement) and measurement.get("scope") == detail.get("scope") == "payments-api"
            and bool(detail.get("cutoff")) and measurement.get("cutoff") == detail["cutoff"]
        ),
        "attempts_bound_to_snapshots": (
            bool(initial_digest and digest) and [row["evidence_digest"] for row in attempts] == [initial_digest, digest]
        ),
        "no_recovery_effect": detail.get("proposal") is None and detail.get("recovery") is None,
    }
    if hosted:
        response_ids = {row["response_id"] for row in attempts}
        checks["distinct_hosted_responses"] = len(response_ids) == 2 and None not in response_ids
    if supplemented:
        change_ids = finding.get("change_ids", [])
        flag_ids = {row["id"] for row in rows if row.get("kind") == "change"
                    and row.get("source") == "feature_flag" and row.get("object_name") == FLAG}
        checks.update({
            "controlled_comparison": (
                measurement.get("status") == "observed" and measurement.get("source") == "controlled-supplement"
                and len(selected) == len(set(selected)) == len(groups) == 4
                and {(r["flag"], r["config"]) for r in groups} == _GROUPS
                and all(r["eligible"] == 25 and r["failed"] == (5 if r["flag"] == "on" else 0) for r in groups)
            ),
            "supplement_linked_to_base": (initial_digest != digest and measurement.get("previous_evidence_digest")
                                          == initial_digest and measurement.get("evidence_digest") == digest),
            "sol_cited_four_groups_and_flag": (
                actual_status[-1:] == ["finding"] and finding.get("status") == "finding"
                and len(change_ids) == 1 and change_ids[0] in flag_ids & citations
                and "impact:eligible-payments" in citations and len(groups) == 4 and all(r["cited_by_sol"] for r in groups)
            ),
            "admitted_to_planner": (
                detail["state"] == "PLANNING" and admission.get("stage") == "sol" and admission.get("evidence_digest") == digest
                and len(planner_jobs) == 1 and planner_jobs[0]["status"] == "queued"
            ),
        })
    else:
        checks.update({
            "comparison_unavailable": (measurement.get("status") == "unavailable" and selected == []
                                       and digest == initial_digest
                                       and not any(row.get("name") == "ledger_rejections_by_treatment" for row in rows)),
            "sol_requested_human_evidence": (
                actual_status[-1:] == ["needs_evidence"] and finding.get("status") == "needs_evidence"
                and bool(finding.get("missing_evidence", "").strip()) and finding.get("change_ids") == []
                and detail["state"] == "NEEDS_REVIEW" and not admission and not planner_jobs
            ),
        })
    reported = [row[key] for row in attempts for key in ("input_tokens", "output_tokens") if row[key] is not None]
    complete = bool(attempts) and all(row["usage_status"] == "measured" for row in attempts)
    return {
        "rubric": CASE_K_RUBRIC, "transport": transport, "incident_id": str(detail["id"]), "state": detail["state"],
        "passed": all(checks.values()), "checks": checks, "attempts": attempts,
        "measurement": {"query": measurement.get("query"), "status": measurement.get("status"), "groups": groups},
        "attributed_flag": FLAG if checks.get("sol_cited_four_groups_and_flag") else None,
        "usage": {"complete": complete, "known_tokens": sum(reported) if reported else None,
                  "total_tokens": sum(reported) if complete else None, "usd": None},
    }
