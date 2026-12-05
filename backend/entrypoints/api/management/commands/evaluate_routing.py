"""Paired, read-only investigation replay on immutable fixture evidence."""
import json
from pathlib import Path
from time import monotonic

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from adapters.fixtures.evidence import build_packet
from adapters.persistence.handoff import (
    ACTIVE_SECONDS_LIMIT, ATTEMPT_SECONDS, PROMPT_AND_OUTPUT_ALLOWANCE, RECOVERABLE_OUTPUT, STEP_LIMIT,
    TOKEN_LIMIT, _digest,
)
from adapters.reasoning.contracts import ReasoningFailure
from adapters.reasoning.measurement import fallback_inputs, pin_cohorts
from adapters.reasoning.openai import OpenAIReasoning
from adapters.reasoning.workflow import _public_context, propose
from config.env import worker_openai_settings, worker_role_models
from core.domain.actions import ReasoningOutput


ARMS = {"luna_only": ("luna",), "sol_only": ("sol",), "cascade": ("luna", "sol")}


class ScriptedAnswers:
    """An explicitly synthetic input to the production validators. No billing claims."""
    def __init__(self, responses, lookup):
        self.responses, self.lookup = responses, lookup

    def propose(self, request):
        stage = request.context["routing_stage"]
        key = self.lookup["fallback" if request.context.get("prior_attempt") else stage]
        return ReasoningOutput("scripted", True, json.dumps(self.responses[key]), model="scripted-" + stage,
                               usage_status="simulated")


def grade(status, result, expected):
    checks = {"status": status == expected["status"]}
    if expected["status"] == "finding":
        checks.update(owner=result.get("owner") == expected.get("owner"),
                      change_ids=set(result.get("change_ids", [])) == set(expected["change_ids"]))
    checks["required_evidence"] = set(expected.get("required_evidence", [])) <= set(result.get("evidence_ids", []))
    return {"expected_status": expected["status"], "checks": checks, "passed": all(checks.values())}


def trial(arm, snapshot, provider, expected):
    current, fallback, steps = snapshot, {}, []
    charged_tokens, active_seconds = 0, 0
    for stage in ARMS[arm]:
        packet = {**current, "routing_stage": stage}
        if fallback:
            packet["fallback_context"] = fallback
        snapshot_digest = _digest(current)
        result, meta, dispatched, wire_digest = {}, {}, False, None
        started = monotonic()
        try:
            wire = _public_context("investigator", packet)
            wire_digest = _digest(wire)
            reservation = len(json.dumps(wire, ensure_ascii=True).encode("ascii")) + PROMPT_AND_OUTPUT_ALLOWANCE
            if (charged_tokens + reservation > TOKEN_LIMIT or active_seconds + ATTEMPT_SECONDS > ACTIVE_SECONDS_LIMIT
                    or len(steps) >= STEP_LIMIT):
                raise ReasoningFailure("incident-budget-exhausted")
            dispatched = True
            started = monotonic()
            result = propose("investigator", packet, provider=provider)
            status, meta = result["status"], result["provider"]
        except ReasoningFailure as exc:
            status, meta = exc.code, exc.metadata
            if status == "provider_not_configured":
                dispatched = False
        elapsed = monotonic() - started
        rubric = grade(status, result, expected)
        steps.append({"stage": stage, "status": status, "provider": meta, "dispatched": dispatched,
                      "elapsed_ms": round(elapsed * 1000, 3), "rubric": rubric,
                      "evidence_digest": snapshot_digest, "wire_digest": wire_digest,
                      "measurement": fallback.get("measurement"),
                      "answer": {k: result[k] for k in ("owner", "change_ids", "evidence_ids") if k in result}})
        if dispatched:
            measured = meta.get("tokens_used")
            charged_tokens += (measured if meta.get("usage_status") == "measured" and type(measured) is int
                               and (measured > 0 or status in ("finding", "needs_evidence", "no_incident"))
                               else reservation)
            active_seconds += elapsed
        if status != "needs_evidence" and status not in RECOVERABLE_OUTPUT:
            break
        if stage == "luna" and arm == "cascade":
            updated, fallback = fallback_inputs(current, status, result)
            if updated is not current:
                fallback["measurement"].update(previous_evidence_digest=snapshot_digest, evidence_digest=_digest(updated))
            current = updated
    return {"status": steps[-1]["status"], "passed": steps[-1]["rubric"]["passed"], "steps": steps}


def summarize_arm(trials):
    calls = [s for row in trials for s in row["steps"] if s["dispatched"]]
    measured = partial = known_tokens = measured_tokens = 0
    for step in calls:
        meta = step["provider"]
        reported = [n for key in ("input_tokens", "output_tokens") if type(n := meta.get(key)) is int and n >= 0]
        if meta.get("usage_status") == "measured" and len(reported) == 2:
            measured += 1
            measured_tokens += sum(reported)
            known_tokens += sum(reported)
        elif reported:
            partial += 1
            known_tokens += sum(reported)
    passed = sum(t["passed"] for t in trials)
    return {"trials": len(trials), "passed": passed, "calls": len(calls), "metered_calls": measured,
            "partial_calls": partial, "unmetered_calls": len(calls) - measured - partial,
            "measured_tokens": measured_tokens, "known_tokens_lower_bound": known_tokens,
            "tokens_per_passing_diagnosis": known_tokens / passed if calls and measured == len(calls) and passed else None,
            "tokens_per_passing_diagnosis_lower_bound": known_tokens / passed if (measured or partial) and passed else None}


def paired_outcomes(reports):
    def by_pair(arm):
        return {(r.get("case_index", r["case"]), r["repeat"], r["digest"]): r for r in reports[arm]}

    cascade = by_pair("cascade")
    comparisons = {}
    for arm in ("luna_only", "sol_only"):
        other = by_pair(arm)
        common = cascade.keys() & other.keys()
        cells = {"both_passed": 0, "cascade_only_passed": 0, "baseline_only_passed": 0, "neither_passed": 0}
        for key in common:
            a, b = cascade[key]["passed"], other[key]["passed"]
            outcome = ("both_passed" if a and b else "cascade_only_passed" if a else
                       "baseline_only_passed" if b else "neither_passed")
            cells[outcome] += 1
        comparisons[arm] = {"paired_trials": len(common), **cells}

    first = [t for t in cascade.values() if t["steps"][0]["dispatched"]]
    escalations = [t for t in first if len(t["steps"]) == 2 and t["steps"][1]["dispatched"]]
    correct = [t for t in escalations if t["steps"][0]["rubric"]["passed"]]
    incorrect = [t for t in escalations if not t["steps"][0]["rubric"]["passed"]]
    abstentions = [t for t in first if t["steps"][0]["status"] == "needs_evidence" and t["steps"][0]["rubric"]["passed"]]
    accepts = [t for t in first if t["steps"][0]["status"] in ("finding", "no_incident")]

    def count(matches, group, eligible):
        cases = [{key: row[key] for key in ("case", "case_index", "repeat", "digest") if key in row}
                 for row in matches]
        return {"count": len(cases), "denominator": len(group), "eligible": eligible, "cases": cases}

    return {"cascade_vs": comparisons, "cascade_trajectories": {
        "sol_rescues": count((t for t in incorrect if t["passed"]), incorrect,
                             "dispatched fallbacks after a rubric-failing Luna step"),
        "harmful_overrides": count((t for t in correct if not t["passed"]), correct,
                                   "dispatched fallbacks after a rubric-passing Luna step"),
        "fallback_after_justified_abstention": count((t for t in correct if t["steps"][0]["status"] == "needs_evidence"),
                                                     abstentions, "rubric-passing Luna abstentions"),
        "incorrect_luna_acceptances": count((t for t in accepts if not t["steps"][0]["rubric"]["passed"]), accepts,
                                            "terminal Luna findings or no-incident answers"),
    }}


class Command(BaseCommand):
    help = "Compare Luna, Sol and conditional fallback; never create incidents, grants or recovery effects."

    def add_arguments(self, parser):
        parser.add_argument("--cases", type=Path, default=settings.BASE_DIR / "tests/acceptance/routing-trials.json")
        parser.add_argument("--provider", choices=("scripted", "openai"), default="scripted")
        parser.add_argument("--repeats", type=int, default=1)

    def handle(self, *args, **options):
        if not 1 <= options["repeats"] <= 10:
            raise CommandError("Use between one and ten repeats.")
        suite = json.loads(options["cases"].read_text(encoding="utf-8"))
        live = options["provider"] == "openai"
        models = worker_role_models(settings.ENV_FILE)
        key, _, tier = worker_openai_settings(settings.ENV_FILE) if live else ("", "", "")
        reports = {arm: [] for arm in ARMS}
        for case_index, case in enumerate(suite["cases"]):
            packet = build_packet(case["dataset"], case["cutoff"], raw_only=True)
            cohorts = pin_cohorts(packet)
            if cohorts:
                packet["pinned_cohorts"] = cohorts
            digest = _digest(packet)
            provider = (OpenAIReasoning(api_key=key, model=models["luna"], service_tier=tier, role_models=models) if live else
                        ScriptedAnswers(suite["responses"], case["responses"]))
            if live and not provider.configured:
                raise CommandError("Configure the OpenAI provider before requesting hosted trials.")
            for index in range(options["repeats"]):
                for arm in ARMS:
                    row = trial(arm, packet, provider, case["expected"])
                    reports[arm].append({"case": case["name"], "case_index": case_index, "repeat": index + 1,
                                         "digest": digest, **row})
        summary = {arm: summarize_arm(trials) for arm, trials in reports.items()}
        self.stdout.write(json.dumps({"provider": options["provider"], "corpus": suite["name"],
                                     "models": models if live else {}, "summary": summary,
                                     "paired": paired_outcomes(reports), "runs": reports}, indent=2))
