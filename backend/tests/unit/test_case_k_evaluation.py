import json

import pytest

from core.usecases.case_k_evaluation import FLAG, MEASUREMENT, grade_case_k_leg


def fixture(supplemented):
    cutoff = "2026-12-03T02:05:00+06:00"
    digest = "supplemented" if supplemented else "base"
    groups = [{"id": f"{flag}-{config}", "name": "ledger_rejections_by_treatment", "source": "controlled-supplement",
               "flag_object": FLAG, "config_object": "ledger-limits",
               "flag": flag, "config": config, "eligible": 25, "failed": 5 if flag == "on" else 0}
              for flag in ("off", "on") for config in ("old", "new")] if supplemented else []
    ids = [row["id"] for row in groups]
    measurement = {"query": MEASUREMENT, "status": "observed" if supplemented else "unavailable",
                   "scope": "payments-api", "cutoff": cutoff, "evidence_ids": ids, "prediction_a": "flag varies",
                   "prediction_b": "config varies"}
    if supplemented:
        measurement.update(source="controlled-supplement", previous_evidence_digest="base", evidence_digest=digest)
    decision = "finding" if supplemented else "needs_evidence"
    history = []
    for job, stage, status, snapshot in [(1, "luna", "needs_evidence", "base"), (2, "sol", decision, digest)]:
        history.append({"type": "model_attempt_receipt", "actor": "investigator", "payload": {
            "job": job, "attempt": 1, "stage": stage, "result_status": status, "verdict": "valid",
            "evidence_digest": snapshot, "provider": {"adapter": "openai", "model": "demo-model", "input_tokens": 10,
            "output_tokens": 5, "usage_status": "measured", "response_id": f"resp_{job}", "private": "hidden"}}})
        if stage == "luna":
            history.append({"type": "measurement_completed", "actor": "investigator", "payload": measurement})
    return {"id": "test-episode", "dataset_id": "advanced/scenario-K", "scope": "payments-api", "cutoff": cutoff,
            "evidence_digest": digest, "history": history, "state": "PLANNING" if supplemented else "NEEDS_REVIEW",
            "evidence": [{"id": "flag", "kind": "change", "source": "feature_flag", "object_name": FLAG}, *groups],
            "finding": {"status": decision, "change_ids": ["flag"] if supplemented else [],
                        "missing_evidence": "" if supplemented else "Which traffic groups reject?",
                        "summary": "hidden", "evidence_ids": ["impact:eligible-payments", "flag", *ids] if supplemented else []},
            "admission": {"stage": "sol", "evidence_digest": digest} if supplemented else None,
            "jobs": [{"task": "planner", "status": "queued"}] if supplemented else [], "proposal": None, "recovery": None}


def grade(detail, supplemented, transport="hosted"):
    return grade_case_k_leg(detail, supplemented=supplemented, initial_digest="base", transport=transport)


@pytest.mark.parametrize("supplemented", [False, True])
def test_expected_case_k_witness_and_safe_report(supplemented):
    result = grade(fixture(supplemented), supplemented)
    assert result["passed"], result["checks"]
    assert result["attempts"][0]["response_id"] == "resp_1"
    assert result["usage"] == {"complete": True, "known_tokens": 30, "total_tokens": 30, "usd": None}
    assert "hidden" not in json.dumps(result)


def test_partial_usage_is_only_a_lower_bound_and_offline_usage_is_unknown():
    episode = fixture(False)
    provider = episode["history"][-1]["payload"]["provider"]
    provider.update(usage_status="partial", input_tokens=None)
    assert grade(episode, False)["usage"] == {"complete": False, "known_tokens": 20, "total_tokens": None, "usd": None}
    assert grade(episode, False, "scripted")["usage"]["known_tokens"] is None


@pytest.mark.parametrize("change", ["omitted", "duplicate_group", "wrong_change", "wrong_scope", "wrong_counts",
                                    "wrong_tool", "wrong_source", "stale_snapshot"])
def test_a_valid_json_finding_does_not_imply_a_pass(change):
    episode = fixture(True)
    measurement = episode["history"][1]["payload"]
    if change == "omitted":
        episode["finding"]["evidence_ids"].pop()
    elif change == "duplicate_group":
        episode["evidence"][-1].update(flag="off", config="old")
    elif change == "wrong_change":
        episode["finding"]["change_ids"] = ["some-config-change"]
    elif change == "wrong_scope":
        measurement["scope"] = "another-service"
    elif change == "wrong_counts":
        episode["evidence"][-1]["failed"] = 0
    elif change == "wrong_tool":
        measurement["query"] = "join_logs_to_spans"
    elif change == "wrong_source":
        measurement["source"] = "model"
    else:
        episode["history"][-1]["payload"]["evidence_digest"] = "base"
    assert not grade(episode, True)["passed"]


def test_refusal_or_non_dispatch_is_not_a_human_help_pass():
    episode = fixture(False)
    episode["history"][-1]["payload"].update(result_status=None, verdict="invalid_json")
    assert not grade(episode, False)["passed"]
    episode["history"].clear()
    assert not grade(episode, False)["passed"]


def test_a_replayed_or_non_hosted_response_cannot_attest_to_two_live_calls():
    episode = fixture(True)
    provider = episode["history"][-1]["payload"]["provider"]
    provider["response_id"] = "resp_1"
    assert not grade(episode, True)["checks"]["distinct_hosted_responses"]
    provider["response_id"] = "resp_2"
    provider["adapter"] = "scripted"
    assert not grade(episode, True)["passed"]
