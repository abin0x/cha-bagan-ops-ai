"""Read-only, scoped procedural guidance. No model-generated claim enters either ranking leg."""
import json
import math
import re
from time import monotonic

from django.conf import settings
from django.db import ProgrammingError, connection, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from . import lesson_encoder
from .lesson_schema import optional_schema_missing
from .lessons import digest
from .models import LessonEmbeddingJob, LessonLookup, LessonVersion, ReasoningJob

RANKER = "fts-cosine-rrf60-v2"
TECHNICAL = re.compile(r"[a-zA-Z][a-zA-Z0-9._-]{0,158}\Z")
TABLE = "persistence_lessonversion"


def _facts(snapshot):
    facts, terms = set(), set()
    if snapshot.get("impact", {}).get("failed", 0) > 0:
        facts.add("impact:errors")
    for row in snapshot.get("evidence", []):
        kind = row.get("kind")
        if kind not in {"metric", "span", "log", "change"}:
            continue
        facts.add(f"kind:{kind}")
        activity = row.get("impact_window_activity", row.get("window_activity"))
        if activity is None and row.get("basis") in ("window_total", "gauge"):
            activity = row.get("value")
        active_metric = kind == "metric" and type(activity) in (int, float) and activity > 0
        for key, prefix in (("name", "metric"), ("field", "field"), ("response_flags", "flag")):
            value = (row.get(key) or (row.get("labels") or {}).get(key))
            if not isinstance(value, str) or not TECHNICAL.fullmatch(value):
                continue
            if key == "response_flags" and kind == "metric" and not active_metric:
                continue
            facts.add(f"{prefix}:{value}")
            if key == "name" and active_metric:
                facts.add(f"active:{value}")
            # Identifiers stay in the hard predicates. Human-sized terms go to the local encoder.
            pieces = re.sub(r"([a-z])([A-Z])", r"\1 \2", value).lower()
            terms.update(word for word in re.split(r"[^a-z0-9]+", pieces)
                         if len(word) >= 2 and word not in {"total", "envoy", "istio", "upstream", "cluster"})
    return sorted(facts), sorted(terms)[:16]


def _eligible(job, snapshot, cutoff, now):
    kind = ("verification", "contingency") if job.task == "planner" else ("diagnostic",)
    protocol = snapshot.get("protocol")
    qs = (LessonVersion.objects.filter(lesson__scope=job.incident.scope, state="approved", approved_at__lte=cutoff,
                                       policy=snapshot.get("learning_policy", ""), kind__in=kind,
                                       protocol__in=["*", protocol] if protocol else ["*"])
          .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=max(cutoff, now)))
          .exclude(source_incident__in=[str(job.incident_id), job.incident.dataset_id])
          .exclude(source_family__in=settings.LESSON_HELD_OUT_FAMILIES))
    facts, _ = _facts(snapshot)
    return qs.filter(document__triggers__contained_by=facts).extra(
        where=[f"NOT (({TABLE}.document -> 'exclusions') ?| %s::text[])",
               f"COALESCE({TABLE}.document -> 'source_review' ->> 'digest','') <> %s",
               f"COALESCE({TABLE}.document -> 'source_review' ->> 'dataset','') <> %s"],
        params=[facts, job.incident.evidence_digest, job.incident.dataset_id])


def _rank(qs, words, vector, floor):
    # The eligibility subquery is shared by both legs and SQL applies its predicates before LIMIT.
    sql, params = qs.order_by().values("pk").query.sql_with_params()
    text_hits, vector_hits = [], []
    missing = None
    with connection.cursor() as cursor:
        if words:
            cursor.execute(f"""
                WITH q AS (SELECT to_tsquery('simple', string_agg(plainto_tsquery('simple', w)::text, ' | ')) AS terms
                           FROM unnest(%s::text[]) AS w)
                SELECT l.id FROM {TABLE} l CROSS JOIN q
                WHERE l.id IN ({sql}) AND l.search_document @@ q.terms
                ORDER BY ts_rank_cd(l.search_document, q.terms) DESC, l.id LIMIT 20
            """, [words, *params])
            text_hits = [row[0] for row in cursor]
        if vector is not None:
            cursor.execute(f"""
                SELECT j.version_id, 1-(j.embedding <=> %s::vector) AS similarity
                FROM persistence_lessonembeddingjob j
                JOIN {TABLE} l ON l.id=j.version_id
                WHERE j.version_id IN ({sql}) AND j.profile=%s AND j.status='complete' AND j.digest=l.digest
                  AND j.embedding IS NOT NULL
                ORDER BY similarity DESC, j.version_id LIMIT 20
            """, [json.dumps(vector, allow_nan=False), *params, lesson_encoder.PROFILE])
            vector_hits = cursor.fetchall()
            cursor.execute(f"""
                SELECT count(*) FROM {TABLE} l WHERE l.id IN ({sql})
                  AND NOT EXISTS (SELECT 1 FROM persistence_lessonembeddingjob j
                                  WHERE j.version_id=l.id AND j.profile=%s AND j.digest=l.digest AND j.status='complete'
                                    AND j.embedding IS NOT NULL)
            """, [*params, lesson_encoder.PROFILE])
            missing = cursor.fetchone()[0]
    scores, ranks = {}, {}
    for rank, key in enumerate(text_hits, 1):
        scores[key] = 1 / (60 + rank)
        ranks[str(key)] = {"text": rank}
    for rank, (key, similarity) in enumerate(vector_hits, 1):
        ranks.setdefault(str(key), {}).update(vector=rank, similarity=similarity)
        if key in scores or (floor is not None and similarity >= floor):
            scores[key] = scores.get(key, 0) + 1 / (60 + rank)
    ordered = sorted(scores, key=lambda key: (-scores[key], str(key)))[:3]
    return ordered, ranks, missing


def _response(receipt):
    current = receipt.details
    return {"lookup_id": str(receipt.pk), "mode": current["mode"], "reason": current["reason"],
            "lessons": current["lessons"] if current["dispatch"] and settings.LESSON_RETRIEVAL_MODE == "on" else []}


def _bank(scope):
    excluded = sorted(settings.LESSON_HELD_OUT_FAMILIES)
    ready = LessonEmbeddingJob.objects.filter(version_id=OuterRef("pk"), digest=OuterRef("digest"),
                                             profile=lesson_encoder.PROFILE, status="complete")
    versions = (LessonVersion.objects.filter(state="approved", lesson__scope=scope)
                .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
                .exclude(source_family__in=excluded).order_by("pk")
                .annotate(vector_ready=Exists(ready))
                .values_list("pk", "digest", "source_family", "approved_at", "expires_at", "vector_ready"))
    with transaction.atomic():
        rows = [[str(value) for value in row] for row in versions]
    return digest([scope, RANKER, lesson_encoder.PROFILE, excluded, rows]), sorted({row[2] for row in rows})


def _cosine_floor(bank):
    configured = str(settings.LESSON_VECTOR_MIN_SIMILARITY).strip()
    if not configured:
        return None, "uncalibrated"
    if not bank or settings.LESSON_CALIBRATED_BANK_DIGEST != bank[0]:
        return None, "calibration_bank_mismatch"
    try:
        floor = float(configured)
    except ValueError:
        floor = float("nan")
    if not math.isfinite(floor) or not -1 <= floor <= 1:
        return None, "invalid_calibration_threshold"
    return floor, "calibrated"


def retrieve_guidance(*, job_id, attempt, packet):
    """Look up the authoritative persisted snapshot for this worker job, ignoring caller-supplied facts."""
    try:
        return _retrieve(job_id, attempt)
    except ProgrammingError as exc:
        if not optional_schema_missing(exc):
            raise
        # An old replica schema may lack even the retrieval-receipt table. The worker
        # still records this reason in its durable reasoning event.
        return {"lookup_id": None, "mode": "off", "reason": "lesson_schema_unavailable", "lessons": []}


def _retrieve(job_id, attempt):
    configured = settings.LESSON_RETRIEVAL_MODE
    if configured not in {"off", "shadow", "on"}:
        raise ValueError("LESSON_RETRIEVAL_MODE must be off, shadow or on")
    if configured == "off":
        return {"lookup_id": None, "mode": "off", "reason": "disabled", "lessons": []}
    job = ReasoningJob.objects.select_related("incident").get(pk=job_id)
    if job.task not in ("investigator", "investigator_sol", "planner"):
        return {"lookup_id": None, "mode": "off", "reason": "unsupported_role", "lessons": []}
    with transaction.atomic():
        seen = LessonLookup.objects.filter(job=job, attempt=attempt).first()
    if seen:
        return _response(seen)
    started = monotonic()
    snapshot = job.incident.packet
    cutoff = job.incident.created_at
    captured_bank = (_bank(job.incident.scope) if settings.LESSON_EVAL_CAPTURE or
                     str(settings.LESSON_VECTOR_MIN_SIMILARITY).strip() else None)
    floor, calibration = _cosine_floor(captured_bank)
    qs = _eligible(job, snapshot, cutoff, timezone.now())
    _, words = _facts(snapshot)
    question = ("Which post-change measurement should verify recovery?" if job.task == "planner" else
                "Which observation would help distinguish the cause?")
    semantic_query = f"{question} Observed terms: {', '.join(words)}."
    vector, encoder_error = None, ""
    if settings.LESSON_VECTOR_ENABLED and words:
        try:
            vector = lesson_encoder.encode(semantic_query)
        except (lesson_encoder.EncoderUnavailable, ValueError):
            encoder_error = "encoder_unavailable"
    mode, store_error = ("hybrid" if vector is not None else "text_only"), ""
    try:
        with transaction.atomic():
            ordered, ranks, missing = _rank(qs, words, vector, floor)
    except ProgrammingError as exc:
        if not optional_schema_missing(exc):
            raise
        store_error = "retrieval_schema_unavailable"
        try:
            with transaction.atomic():
                ordered, ranks, missing = _rank(qs, words, None, None)
            mode = "text_only"
        except ProgrammingError as text_error:
            if not optional_schema_missing(text_error):
                raise
            mode, ordered, ranks, missing = "off", [], {}, None
    if settings.LESSON_EVAL_CAPTURE:
        # The exact-only control orders exact compatibility matches by the number of proven prerequisites.
        exact = sorted(qs.values_list("pk", "document"), key=lambda row: (-len(row[1]["triggers"]), str(row[0])))
        for rank, (key, _) in enumerate(exact[:20], 1):
            ranks.setdefault(str(key), {})["exact"] = rank
    with transaction.atomic():
        # Approval and revocation serialize against these rows. Stable lock order avoids cross-run cycles.
        available = {v.pk: v for v in qs.filter(pk__in=ordered).select_for_update(of=("self",)).order_by("pk")}
        lessons = []
        for key in ordered:
            if key not in available:
                continue
            version = available[key]
            lessons.append({"lesson_version_id": f"lesson:{key}", "version": version.version, "kind": version.kind,
                            "suggested_check": version.document["suggested_check"],
                            "applies_when": version.document["triggers"], "exclude_when": version.document["exclusions"]})
        detail = {"mode": mode, "dispatch": configured == "on",
                  "reason": store_error if mode == "off" else ("matched" if lessons else "no_applicable_lesson"), "lessons": lessons,
                  "ranker": RANKER, "profile": lesson_encoder.PROFILE, "query_digest": digest([words, semantic_query]),
                  "scope": job.incident.scope, "protocol": snapshot.get("protocol"), "policy": snapshot.get("learning_policy"),
                  "task": job.task, "ranks": ranks, "missing_embeddings": missing, "encoder_error": encoder_error,
                  "store_error": store_error,
                  "elapsed_ms": round((monotonic() - started) * 1000), "vector_threshold": floor,
                  "calibration": calibration}
        if captured_bank and _bank(job.incident.scope) == captured_bank:
            detail.update(bank_digest=captured_bank[0], source_families=captured_bank[1])
        elif floor is not None:
            detail["calibration"] = "bank_changed_during_lookup"
            detail["lessons"] = [hit for hit in lessons if "text" in ranks[hit["lesson_version_id"].removeprefix("lesson:")]]
        receipt, _ = LessonLookup.objects.get_or_create(job=job, attempt=attempt, defaults={
            "snapshot_digest": job.incident.evidence_digest, "cutoff": cutoff, "details": detail})
    return _response(receipt)


def guidance_current(guidance, *, lock=False):
    lessons = (guidance or {}).get("lessons", [])
    if not lessons:
        return True
    try:
        with transaction.atomic():
            return _still_current(guidance, lessons, lock)
    except LessonLookup.DoesNotExist:
        return False
    except ProgrammingError as exc:
        if not optional_schema_missing(exc):
            raise
        return False


def _still_current(guidance, lessons, lock):
    receipt = LessonLookup.objects.select_related("job__incident").get(pk=guidance["lookup_id"])
    if lessons != _response(receipt)["lessons"] or settings.LESSON_RETRIEVAL_MODE != "on":
        return False
    ids = [item["lesson_version_id"].removeprefix("lesson:") for item in lessons]
    job = receipt.job
    if receipt.snapshot_digest != job.incident.evidence_digest:
        return False
    if any("text" not in receipt.details["ranks"].get(key, {}) for key in ids):
        bank = _bank(job.incident.scope)
        floor, status = _cosine_floor(bank)
        if status != "calibrated" or bank[0] != receipt.details.get("bank_digest") or floor != receipt.details.get("vector_threshold"):
            return False
    rows = _eligible(job, job.incident.packet, receipt.cutoff, timezone.now()).filter(pk__in=ids).order_by("pk")
    if lock:
        rows = rows.select_for_update(of=("self",))
    return len(list(rows.values_list("pk", flat=True))) == len(ids)
