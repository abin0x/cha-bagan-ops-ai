"""Exercise both Case K investigations through the worker with simulated HTTPS replies."""
import json
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from adapters.persistence.models import ControlledRecovery


@pytest.mark.django_db(transaction=True)
def test_paired_case_k_records_four_calls_and_recovers_report_without_dispatch(monkeypatch, tmp_path):
    monkeypatch.setenv("CASE_K_PROVIDER_ENV_FILE", str(tmp_path / "unused.env"))
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_INVESTIGATOR_MODEL", "luna-test")
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL", "sol-test")
    monkeypatch.setenv("OPENAI_SERVICE_TIER", "")
    packets = []

    def exchange(payload, api_key):
        assert api_key == "test-key" and payload["max_output_tokens"] == 1600
        assert payload["text"]["format"]["name"] == "investigator"
        packet = json.loads(payload["input"])
        stage = packet["routing_stage"]
        packets.append(packet)
        assert "rules_finding" not in packet and "diagnosis" not in packet
        answer = {"status": "needs_evidence", "summary": "The changes coincide.",
                  "owner": "", "alternative": "", "change_ids": [], "evidence_ids": ["impact:eligible-payments"],
                  "missing_evidence": "Which matched cohorts have duplicate-key rejections?"}
        if stage == "luna":
            assert payload["model"] == "luna-test"
            assert not any(row["id"].startswith("cohort:") for row in packet["evidence"])
            answer["evidence_query"] = {"name": "rejections_by_flag_and_config",
                                        "prediction_a": "Only flag-on payments reject for both config versions.",
                                        "prediction_b": "Only the new config rejects for both flag states."}
        else:
            assert stage == "sol" and payload["model"] == "sol-test"
            observed = packet["measurement"]
            if observed["status"] == "observed":
                flag = next(r["id"] for r in packet["evidence"] if r.get("object_name") == "ledger.strict-idempotency")
                answer.update(status="finding", summary="Only flag-on payments reject across config versions.",
                              alternative="Flag-off payments pass under both configs.", change_ids=[flag],
                              evidence_ids=["impact:eligible-payments", flag, *observed["evidence_ids"]], missing_evidence="")
            else:
                assert observed["status"] == "unavailable" and observed["evidence_ids"] == []
        return {"id": f"resp_test_{len(packets)}", "_request_id": f"req_test_{len(packets)}",
                "model": payload["model"], "status": "completed", "service_tier": "default",
                "usage": {"input_tokens": 50, "output_tokens": 20},
                "output": [{"type": "message", "role": "assistant",
                            "content": [{"type": "output_text", "text": json.dumps(answer)}]}]}

    monkeypatch.setattr("adapters.reasoning.openai.request_response", exchange)
    run = ["--provider", "openai", "--run-id", str(uuid4())]
    out = tmp_path / "case-k.json"
    call_command("evaluate_case_k", *run, "--output", str(out))
    report = json.loads(out.read_text(encoding="utf-8"))
    assert [p["routing_stage"] for p in packets] == ["luna", "sol", "luna", "sol"]
    assert packets[0] == packets[2]
    assert report["same_luna_input"] and report["passed"]
    assert report["arms"]["without_measurement"]["state"] == "NEEDS_REVIEW"
    assert report["arms"]["with_measurement"]["state"] == "PLANNING"
    assert all(arm["passed"] for arm in report["arms"].values())
    assert not ControlledRecovery.objects.exists()

    def reject_dispatch(*args, **kwargs):
        pytest.fail("An existing run attempted another provider call")

    monkeypatch.setattr("adapters.reasoning.openai.request_response", reject_dispatch)
    with pytest.raises(CommandError):
        call_command("evaluate_case_k", *run, "--output", str(tmp_path / "duplicate.json"))
    monkeypatch.delenv("OPENAI_API_KEY")
    recovered = tmp_path / "recovered.json"
    call_command("evaluate_case_k", *run, "--report-only", "--output", str(recovered))
    restored = json.loads(recovered.read_text(encoding="utf-8"))
    for key in ("provider", "arms", "passed", "same_luna_input"):
        assert restored[key] == report[key]
