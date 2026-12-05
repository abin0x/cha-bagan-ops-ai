"""Run one bounded, paired hosted Case K investigation in an isolated evaluation database."""
import hashlib
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone

from adapters.persistence import handoff
from adapters.persistence.models import EventRecord, ReasoningJob
from adapters.reasoning.openai import OpenAIReasoning
from adapters.reasoning.workflow import SECRET
from config.env import worker_openai_settings, worker_role_models
from core.usecases import case_k_evaluation


DATASET = "advanced/scenario-K"
CUTOFF = "2026-12-03T02:05:00+06:00"
ARMS = ("without_measurement", "with_measurement")


def source_revision():
    try:
        result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=settings.BASE_DIR, text=True,
                                capture_output=True, check=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip()


def record(stream, kind, payload):
    last = EventRecord.objects.filter(stream_id=stream).order_by("-version").values_list("version", flat=True).first()
    EventRecord.objects.create(stream_id=stream, version=(last or 0) + 1, type=kind, payload=payload,
                               actor="case-k-evaluation", occurred_at=timezone.now())


class InvestigationOnly:
    def __init__(self, provider, stream, arm):
        self.provider, self.stream, self.arm = provider, stream, arm
        self.stage = None
        self.sent = set()

    def propose(self, request):
        stage = request.context.get("routing_stage")
        if request.task != "investigator" or stage != self.stage or stage in self.sent or stage not in {"luna", "sol"}:
            raise CommandError("Refused a repeat or out-of-scope model request.")
        if stage == "luna" and ("measurement" in request.context or
                                any(row["id"].startswith("cohort:") for row in request.context["evidence"])):
            raise CommandError("The first Investigator could see the controlled supplement.")
        self.sent.add(stage)
        record(self.stream, "case_k_dispatch", {"arm": self.arm, "stage": stage,
                                                 "input_sha256": handoff._digest(request.context)})
        answer = self.provider.propose(request)
        # Preserve the model's submitted claim independently of the worker's subsequent admission check.
        try:
            raw = json.loads(answer.raw)
        except (ValueError, TypeError):
            raw = None
        choice = {}
        if isinstance(raw, dict):
            for key in ("status", "summary", "alternative", "missing_evidence"):
                if isinstance(raw.get(key), str):
                    choice[key] = SECRET.sub("[redacted]", raw[key])[:600]
            query = raw.get("evidence_query")
            if isinstance(query, dict):
                choice["requested_query"] = {key: SECRET.sub("[redacted]", query[key])[:360]
                                             for key in ("name", "prediction_a", "prediction_b") if isinstance(query.get(key), str)}
            visible = {r["id"] for r in request.context["evidence"]}
            for key in ("evidence_ids", "change_ids"):
                if isinstance(raw.get(key), list):
                    choice[key] = [v for v in raw[key] if isinstance(v, str) and v in visible][:32]
        record(self.stream, "case_k_answer", {"arm": self.arm, "stage": stage, "decision": choice})
        return answer


def report(stream):
    events = list(EventRecord.objects.filter(stream_id=stream).order_by("version").values("type", "payload", "occurred_at"))
    if not events:
        raise CommandError("No evaluation with that run ID exists in this database.")
    if events[-1]["type"] == "case_k_report":
        return events[-1]["payload"]
    meta = events[0]["payload"]
    arms = {}
    first_inputs = []
    for name in ARMS:
        binding = next((e["payload"] for e in events if e["type"] == "case_k_arm" and e["payload"]["arm"] == name), None)
        if binding is None:
            arms[name] = {"passed": False, "state": "NOT_STARTED"}
            continue
        detail = handoff.detail(binding["incident_id"])
        result = case_k_evaluation.grade_case_k_leg(detail, supplemented=name == "with_measurement",
                                                    initial_digest=binding["initial_digest"], transport="hosted")
        dispatched = [e["payload"] for e in events if e["type"] == "case_k_dispatch" and e["payload"]["arm"] == name]
        decisions = [e["payload"] for e in events if e["type"] == "case_k_answer" and e["payload"]["arm"] == name]
        result["dispatches"] = dispatched
        result["submitted_decisions"] = decisions
        first_inputs.extend(p["input_sha256"] for p in dispatched if p["stage"] == "luna")
        arms[name] = result
    same = len(first_inputs) == 2 and first_inputs[0] == first_inputs[1]
    return {**meta, "started_at": events[0]["occurred_at"].isoformat(), "arms": arms, "same_luna_input": same,
            "passed": same and all(arm["passed"] for arm in arms.values()),
            "requests_dispatched": sum(e["type"] == "case_k_dispatch" for e in events)}


class Command(BaseCommand):
    help = "Run 0–4 hosted investigator requests against the two Case K snapshots. Use a dedicated database with no workers."

    def add_arguments(self, parser):
        parser.add_argument("--provider", required=True, choices=["openai"])
        parser.add_argument("--run-id", type=UUID, required=True)
        parser.add_argument("--output", type=Path, required=True)
        parser.add_argument("--report-only", action="store_true")

    def handle(self, *args, **options):
        run_id, path = str(options["run_id"]), Path(options["output"])
        stream = "case-k-eval:" + run_id
        if not options["report_only"]:
            if EventRecord.objects.filter(stream_id=stream).exists():
                raise CommandError("This run ID was already started. Use --report-only to recover its evidence.")
            env_file = Path(os.environ.get("CASE_K_PROVIDER_ENV_FILE") or settings.ENV_FILE)
            key, _, tier = worker_openai_settings(env_file)
            models = worker_role_models(env_file)
            provider = OpenAIReasoning(api_key=key, model=models["luna"], service_tier=tier, role_models=models)
            if not provider.configured:
                raise CommandError("The configured project credential is missing.")
            supplement = settings.BASE_DIR / "examples/case-k-flag-cohorts.json"
            meta = {"run_id": run_id, "dataset": DATASET, "cutoff": CUTOFF, "provider": "openai",
                    "requested_models": {s: models[s] for s in ("luna", "sol")}, "requested_tier": tier.strip() or None,
                    "rubric": case_k_evaluation.CASE_K_RUBRIC, "source_revision": source_revision(),
                    "rubric_sha256": hashlib.sha256(Path(case_k_evaluation.__file__).read_bytes()).hexdigest(),
                    "supplement_sha256": hashlib.sha256(supplement.read_bytes()).hexdigest()}
            try:
                with transaction.atomic():
                    EventRecord.objects.create(stream_id=stream, version=1, type="case_k_started", actor="case-k-evaluation",
                                               occurred_at=timezone.now(), payload=meta)
            except IntegrityError as exc:
                raise CommandError("This run ID was already started.") from exc
            with override_settings(LESSON_RETRIEVAL_MODE="off", CONTROLLED_RECOVERY_ROOT=None):
                for arm in ARMS:
                    source = str(supplement) if arm == "with_measurement" else ""
                    with patch.dict(os.environ, AGENT_COHORT_FILE=source):
                        data = handoff.start(DATASET, as_of=CUTOFF, actor="case-k-evaluation", reasoning_mode="hosted",
                                             reuse_prior_review=False, idempotency_key=run_id + arm)
                    identity = str(data["id"])
                    record(stream, "case_k_arm", {"arm": arm, "incident_id": identity, "initial_digest": data["evidence_digest"]})
                    wrapper = InvestigationOnly(provider, stream, arm)
                    for stage, task in (("luna", "investigator"), ("sol", handoff.FALLBACK_TASK)):
                        eligible = ReasoningJob.objects.filter(incident_id=identity, task=task, status="queued", attempts=0)
                        if not eligible.exists():
                            break
                        wrapper.stage = stage
                        handoff.process_one(incident_id=identity, provider=wrapper)
            record(stream, "case_k_report", report(stream))
        result = report(stream)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        self.stdout.write(f"Case K {run_id}: {result['requests_dispatched']} dispatches, passed={result['passed']}. Report: {path}")
