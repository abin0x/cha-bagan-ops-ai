from decimal import Decimal

from core.usecases.agent_scorecard import incident_scorecard, summarize


def event(kind, **payload):
    return {"type": kind, "actor": "investigator", "payload": payload}


def receipt(job, inputs, outputs, status="measured", **more):
    return event("model_attempt_receipt", job=job, attempt=1, stage="luna",
                 provider={"model": "test-model", "adapter": "openai", "service_tier": "default",
                           "usage_status": status, "input_tokens": inputs, "output_tokens": outputs,
                           "cached_input_tokens": 0}, **more)


def test_closed_denominator_includes_failed_retried_and_discarded_work():
    first = incident_scorecard([event("reasoning_started", job=3, attempt=1, reserved_tokens=5000),
                                receipt(3, 70, 5, verdict="invalid_json"),
                                receipt(4, 15, 10, verdict="valid"),
                                event("reasoning_finished", job=4, attempt=1),
                                event("controlled_recovery_measured", verification={"status": "verified", "digest": "ok"}),
                                event("h3_closed", verification_digest="ok")])
    second = incident_scorecard([receipt(5, 12, 8, verdict="discarded-stale")])
    rates = {"version": "test-rates", "currency": "USD",
             "models": {"test-model": {"default": {"input": 1, "cached_input": 0.5, "output": 2}}}}
    cohort = summarize([first, second], rates)
    assert cohort["model_attempts"] == 3 and cohort["known_tokens"] == 120
    assert cohort["tokens_per_verified_recovery"] == 120 and cohort["verified_recoveries"] == 1
    assert Decimal(cohort["usd_per_verified_recovery"]) == Decimal("0.000143")


def test_pending_unmetered_and_rule_attempts_do_not_turn_reservations_into_usage():
    run = incident_scorecard([event("reasoning_started", job=1, attempt=1, reserved_tokens=4000),
                              receipt(2, 4, None, "partial"), event("h3_closed", verification_digest="ok"),
                              event("reasoning_started", job=3, attempt=1, adapter="rules", reserved_tokens=0)])
    assert run["model_attempts"] == 2 and run["measured_attempts"] == 0
    assert run["known_tokens"] == 4 and run["tokens_per_verified_recovery"] is None
    assert run["tokens_per_recovery_lower_bound"] == 4


def test_unconfigured_worker_did_not_dispatch_and_zero_success_is_undefined():
    run = incident_scorecard([event("reasoning_started", job=4, attempt=1, reserved_tokens=800),
                              event("reasoning_failed", job=4, attempt=1, error_code="provider_not_configured")])
    assert run["model_attempts"] == 0 and run["tokens_per_verified_recovery"] is None


def test_reopened_or_no_longer_verified_incident_loses_success_until_verified_again():
    measured = event("controlled_recovery_measured", verification={"status": "verified", "digest": "v1"})
    for later in (event("investigation_reopened"), event("controlled_recovery_failed"),
                  event("controlled_application_observed", verification=None),
                  event("controlled_recovery_measured", verification={"status": "unhealthy"})):
        events = [receipt(3, 10, 5), measured, later]
        assert incident_scorecard(events)["tokens_per_verified_recovery"] is None
        assert incident_scorecard(events + [measured])["tokens_per_verified_recovery"] == 15


def test_scripted_routing_exercises_both_validation_paths(capsys):
    import json
    from django.core.management import call_command

    call_command("evaluate_routing")
    report = json.loads(capsys.readouterr().out)
    assert report["provider"] == "scripted"
    assert report["summary"]["cascade"]["passed"] == 3
    assert report["summary"]["luna_only"]["passed"] == 2
    assert report["summary"]["sol_only"]["passed"] == 3
    assert report["summary"]["cascade"]["tokens_per_passing_diagnosis"] is None
    assert report["summary"]["cascade"]["tokens_per_passing_diagnosis_lower_bound"] is None
    assert all([row["digest"] for row in rows] == [row["digest"] for row in report["runs"]["cascade"]]
               for rows in report["runs"].values())
    comparisons = report["paired"]["cascade_vs"]
    assert comparisons["luna_only"] == {"paired_trials": 3, "both_passed": 2, "cascade_only_passed": 1,
                                       "baseline_only_passed": 0, "neither_passed": 0}
    assert comparisons["sol_only"]["both_passed"] == 3
    routes = report["paired"]["cascade_trajectories"]
    assert (routes["sol_rescues"]["count"], routes["sol_rescues"]["denominator"]) == (1, 1)
    assert routes["sol_rescues"]["cases"][0]["case"] == "recoverable-first-answer"
    assert routes["harmful_overrides"]["count"] == routes["incorrect_luna_acceptances"]["count"] == 0
    assert routes["fallback_after_justified_abstention"]["cases"][0]["case"] == "insufficient-at-early-cutoff"
    for trial in report["runs"]["cascade"]:
        assert trial["steps"][-1]["rubric"]["passed"] == trial["passed"]
        for step in trial["steps"]:
            assert step["elapsed_ms"] >= 0 and step["dispatched"] and step["wire_digest"]
            assert step["evidence_digest"] == trial["digest"]


def test_routing_uses_own_cascade_outputs_and_counts_reported_partial_usage(monkeypatch):
    import json
    from django.conf import settings
    from adapters.fixtures.evidence import build_packet
    from entrypoints.api.management.commands.evaluate_routing import ScriptedAnswers, paired_outcomes, trial, summarize_arm

    suite = json.loads((settings.BASE_DIR / "tests/acceptance/routing-trials.json").read_text(encoding="utf-8"))
    case = suite["cases"][0]
    packet = build_packet(case["dataset"], case["cutoff"], raw_only=True)
    expected = {"status": "needs_evidence"}
    def run(name, answers):
        provider = ScriptedAnswers(suite["responses"], answers)
        return {"case": name, "digest": "pinned", "repeat": 1, **trial("cascade", packet, provider, expected)}

    override = run("unjustified override", {"luna": "unresolved", "fallback": "finding"})
    direct = run("incorrect acceptance", {"luna": "finding"})
    # The independently sampled single-model arms may disagree with the actual first cascade response.
    others = [{**record, "passed": True} for record in (override, direct)]
    paired = paired_outcomes({"luna_only": others, "sol_only": others, "cascade": [override, direct]})
    routes = paired["cascade_trajectories"]
    for key, name in (("harmful_overrides", "unjustified override"), ("incorrect_luna_acceptances", "incorrect acceptance")):
        assert (routes[key]["count"], routes[key]["denominator"], routes[key]["cases"][0]["case"]) == (1, 1, name)
    assert routes["sol_rescues"]["denominator"] == 0
    assert paired["cascade_vs"]["sol_only"]["baseline_only_passed"] == 2

    override["steps"][0]["provider"] = {"usage_status": "partial", "input_tokens": 15,
                                        "output_tokens": None, "tokens_used": 15}
    override["steps"][1]["provider"] = {"usage_status": "measured", "input_tokens": 4,
                                        "output_tokens": 3, "tokens_used": 7}
    good = {**direct, "passed": True}
    summary = summarize_arm([override, good])
    assert (summary["metered_calls"], summary["partial_calls"], summary["unmetered_calls"]) == (1, 1, 1)
    assert summary["known_tokens_lower_bound"] == summary["tokens_per_passing_diagnosis_lower_bound"] == 22
    assert summary["measured_tokens"] == 7 and summary["tokens_per_passing_diagnosis"] is None

    monkeypatch.setattr("entrypoints.api.management.commands.evaluate_routing.TOKEN_LIMIT", 1)
    held = run("pre-dispatch budget hold", {})
    assert held["status"] == "incident-budget-exhausted" and not held["steps"][0]["dispatched"]
    assert summarize_arm([held])["calls"] == 0
