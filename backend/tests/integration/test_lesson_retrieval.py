"""Exercise approval, actual PostgreSQL rankers, publication rechecks and the offline encoder."""
from datetime import timedelta
from pathlib import Path

import pytest
from django.contrib.auth.models import Group, Permission
from django.db import connection, transaction
from django.utils import timezone

from adapters.persistence import lesson_encoder
from adapters.persistence.lesson_embedding import run_one
from adapters.persistence.lesson_retrieval import guidance_current, retrieve_guidance
from adapters.persistence.lessons import digest, draft_from_review, import_candidate, transition
from adapters.persistence.models import HandoffIncident, LessonEmbeddingJob, LessonLookup, LessonTransition, ReasoningJob

pytestmark = [pytest.mark.db, pytest.mark.django_db]


def record(key="pending-overflow", version=1, **changes):
    return dict({"key": key, "version": version, "kind": "diagnostic", "scope": "payments-api",
                 "protocol": "HTTP/1", "policy": "p1", "title": "Pending overflow",
                 "suggested_check": "Inspect the pending overflow counter and linked span.",
                 "source_incident": "other-incident", "source_family": "training",
                 "triggers": ["impact:errors", "flag:UO"], "exclusions": ["flag:UH"]}, **changes)


@pytest.fixture
def reviewer(django_user_model):
    user = django_user_model.objects.create_user(username="reviewer")
    user.groups.add(Group.objects.create(name="owner:payments-api"))
    user.user_permissions.add(Permission.objects.get(codename="promote_lesson"))
    return user


def snapshot(protocol="HTTP/1", *, scope="payments-api", flag="UO"):
    return {"protocol": protocol, "impact": {"failed": 3}, "scope": scope, "learning_policy": "p1", "evidence": [
        {"kind": "metric", "name": "envoy_pending_overflow", "value": 3},
        {"kind": "log", "response_flags": flag, "message_excerpt": "raw log text must not enter retrieval"},
    ]}


def create_job(packet=None, task="investigator"):
    packet = snapshot() if packet is None else packet
    inc = HandoffIncident.objects.create(dataset_id="fresh-test", scope=packet["scope"], packet=packet,
                                         evidence_digest=digest(packet), state="INVESTIGATING", priority="P1")
    return ReasoningJob.objects.create(task=task, incident=inc, input_revision=0, priority="P1")


def read(job, attempt=1):
    return retrieve_guidance(job_id=job.pk, attempt=attempt, packet=job.incident.packet)


@pytest.fixture
def lexical(settings):
    settings.LESSON_RETRIEVAL_MODE = "on"
    settings.LESSON_VECTOR_ENABLED = False


def approve(data, reviewer):
    obj = import_candidate(data, reviewer)
    transition(obj.lesson_id, obj.version, "approved", reviewer, "tested on independent controls")
    return obj


def test_only_current_approved_versions_reach_the_correct_role_and_scope(reviewer, lexical, settings):
    version = import_candidate(record(), reviewer)
    assert import_candidate(record(), reviewer).pk == version.pk
    assert LessonTransition.objects.count() == 1
    with pytest.raises(ValueError, match="conflicting"):
        import_candidate(record(title="Different"), reviewer)
    early_job = create_job()
    assert read(early_job)["lessons"] == []
    transition(version.lesson_id, 1, "approved", reviewer, "passed controls")
    assert read(early_job, 2)["lessons"] == []   # memory at incident start was still unpublished
    job = create_job()
    result = read(job)
    assert result["mode"] == "text_only"
    assert [hit["lesson_version_id"] for hit in result["lessons"]] == [f"lesson:{version.pk}"]
    assert read(job)["lookup_id"] == result["lookup_id"]
    assert guidance_current(result)
    for packet in (snapshot("HTTP/2"), snapshot(scope="other"), snapshot(flag="UH"), snapshot(protocol=None)):
        assert read(create_job(packet))["lessons"] == []
    assert read(create_job(task="planner"))["lessons"] == []
    settings.LESSON_HELD_OUT_FAMILIES = ("training",)
    assert not guidance_current(result)
    assert read(create_job())["lessons"] == []
    settings.LESSON_HELD_OUT_FAMILIES = ()
    replacement = approve(record(version=2), reviewer)
    assert not guidance_current(result)
    assert read(job, 2)["lessons"] == []  # new version was published after this run began
    new_result = read(create_job())
    assert new_result["lessons"][0]["lesson_version_id"] == f"lesson:{replacement.pk}"
    transition(version.lesson_id, 2, "revoked", reviewer, "invalid on a later case")
    with transaction.atomic():
        assert not guidance_current(new_result, lock=True)
    assert LessonLookup.objects.get(pk=new_result["lookup_id"]).details["lessons"]


def test_scope_grant_expiry_exclusion_and_shadow(reviewer, lexical, settings, django_user_model):
    doc = record()
    obj = import_candidate(doc, reviewer)
    other = django_user_model.objects.create_user(username="other-owner")
    other.user_permissions.add(Permission.objects.get(codename="promote_lesson"))
    other.groups.add(Group.objects.create(name="owner:other-service"))
    with pytest.raises(PermissionError):
        transition(obj.lesson_id, 1, "approved", other, "out of scope")
    approve(doc, reviewer)
    expired = import_candidate(record("expired", expires_at=(timezone.now()-timedelta(hours=1)).isoformat()), reviewer)
    with pytest.raises(ValueError, match="unexpired"):
        transition(expired.lesson_id, 1, "approved", reviewer, "too late")
    settings.LESSON_RETRIEVAL_MODE = "shadow"
    result = read(create_job())
    assert result["lessons"] == []
    assert LessonLookup.objects.get(pk=result["lookup_id"]).details["lessons"][0]["version"] == 1
    settings.LESSON_RETRIEVAL_MODE = "off"
    assert read(create_job())["lookup_id"] is None


def test_protocol_independent_lesson_can_serve_a_compact_snapshot(reviewer, lexical):
    version = approve(record(protocol="*"), reviewer)
    result = read(create_job(snapshot(protocol=None)))
    assert [hit["lesson_version_id"] for hit in result["lessons"]] == [f"lesson:{version.pk}"]
    for field in ("scope", "policy"):
        with pytest.raises(ValueError):
            import_candidate(record(**{field: "*"}), reviewer)


def test_judge_candidates_need_approval_then_match_case_a_for_each_role(reviewer, lexical, settings):
    import json
    from django.core.management import call_command
    from adapters.fixtures.evidence import build_packet
    file = Path(__file__).resolve().parents[2] / "examples" / "judge-lesson-candidates.jsonl"
    documents = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]
    packet = build_packet("corrected/scenario-A")
    assert all(doc["policy"] == packet["learning_policy"] for doc in documents)
    call_command("lessons", "import", str(file), "--actor", reviewer.get_username())
    early = create_job(packet)
    assert not read(early)["lessons"]
    for doc in documents:
        transition(doc["key"], doc["version"], "approved", reviewer, "independent review of the demo candidate")
    assert not read(early, 2)["lessons"]
    for mode in ("shadow", "on"):
        settings.LESSON_RETRIEVAL_MODE = mode
        for role, expected in (("investigator", "diagnostic"), ("planner", "verification")):
            result = read(create_job(packet, role))
            detail = LessonLookup.objects.get(pk=result["lookup_id"]).details
            assert [item["kind"] for item in detail["lessons"]] == [expected]
            assert bool(result["lessons"]) == (mode == "on")


def test_zero_activity_and_replayed_source_are_ineligible(reviewer, lexical, settings):
    version = approve(record(), reviewer)
    packet = snapshot()
    packet["evidence"] = [{"kind": "metric", "name": "envoy_pending_overflow", "basis": "counter",
                           "value": 9000, "labels": {"response_flags": "UO"}, "impact_window_activity": 0}]
    assert read(create_job(packet))["lessons"] == []
    packet["evidence"][0]["impact_window_activity"] = 2
    job = create_job(packet)
    result = read(job)
    assert result["lessons"][0]["lesson_version_id"] == f"lesson:{version.pk}"
    settings.LESSON_RETRIEVAL_MODE = "shadow"
    assert read(job)["lessons"] == []
    settings.LESSON_RETRIEVAL_MODE = "on"
    source = {"revision": 2, "digest": job.incident.evidence_digest, "actor": "on-call", "dataset": "fresh-test"}
    candidate = approve(record("review-duplicate", source_review=source), reviewer)
    assert all(hit["lesson_version_id"] != f"lesson:{candidate.pk}" for hit in read(create_job(packet))["lessons"])
    with pytest.raises(ValueError, match="redact"):
        import_candidate(record(suggested_check="Use the token Bearer abcdefghijklmnop"), reviewer)


def test_vector_only_needs_cutoff_bound_to_current_scoped_bank(reviewer, settings, monkeypatch):
    if not vector_available():
        pytest.skip("requires pgvector")
    settings.LESSON_VECTOR_ENABLED = True
    settings.LESSON_EVAL_CAPTURE = True
    settings.LESSON_RETRIEVAL_MODE = "on"
    settings.LESSON_VECTOR_MIN_SIMILARITY = ".9"
    settings.LESSON_CALIBRATED_BANK_DIGEST = ""
    monkeypatch.setattr(lesson_encoder, "validate_length", lambda text: None)
    monkeypatch.setattr(lesson_encoder, "encode", lambda text: [1.] + [0.] * 383)
    version = approve(record(title="Inspect congestion", suggested_check="Investigate the delay.",
                             triggers=["impact:errors"], exclusions=[]), reviewer)
    assert run_one()
    unc = read(create_job())
    receipt = LessonLookup.objects.get(pk=unc["lookup_id"])
    assert not unc["lessons"] and receipt.details["ranks"][str(version.pk)]["vector"] == 1
    assert receipt.details["calibration"] == "calibration_bank_mismatch"
    settings.LESSON_CALIBRATED_BANK_DIGEST = receipt.details["bank_digest"]
    resolved = read(create_job())
    assert resolved["lessons"][0]["lesson_version_id"] == f"lesson:{version.pk}"
    assert guidance_current(resolved)
    approve(record("different-procedure", title="Inspect congestion", suggested_check="Inspect delay.",
                   triggers=["impact:errors"], exclusions=[]), reviewer)
    assert not guidance_current(resolved)
    assert read(create_job())["lessons"] == []


def vector_available():
    with connection.cursor() as cursor:
        cursor.execute("""SELECT EXISTS (SELECT 1 FROM pg_attribute
                          WHERE attrelid='persistence_lessonembeddingjob'::regclass AND attname='embedding' AND NOT attisdropped)""")
        return cursor.fetchone()[0]


def test_draft_from_a_named_correction_preserves_lineage_and_requires_approval(reviewer, lexical):
    from adapters.fixtures.evidence import build_packet
    from adapters.persistence.learning import correction_proof
    packet = build_packet("advanced/scenario-I")
    incident = create_job(packet).incident
    proof = correction_proof(packet, packet["rules_finding"])
    incident.review = {"actor": "on-call", "decision": "correct", "finding_revision": 2,
                       "evidence_digest": incident.evidence_digest, "lesson": proof}
    incident.save(update_fields=["review"])
    version = draft_from_review(incident.pk, key="reviewed-pool", number=1, family="incident-family", actor=reviewer)
    assert version.state == "candidate"
    assert version.document["source_review"]["revision"] == 2
    assert version.source_incident == str(incident.pk)
    assert set(version.document["triggers"]) == {"field:trafficPolicy.connectionPool.http.http1MaxPendingRequests",
                                                "impact:errors"}
    assert not LessonEmbeddingJob.objects.filter(version=version).exists()


def test_frozen_capture_exports_only_ranks_for_independent_grading(reviewer, settings, monkeypatch):
    if not vector_available():
        pytest.skip("requires pgvector")
    from io import StringIO
    import json
    from django.core.management import call_command
    from tools.evaluate_retrieval import evaluate
    settings.LESSON_VECTOR_ENABLED = True
    settings.LESSON_RETRIEVAL_MODE = "shadow"
    settings.LESSON_EVAL_CAPTURE = True
    settings.LESSON_VECTOR_MIN_SIMILARITY = ""
    monkeypatch.setattr(lesson_encoder, "validate_length", lambda text: None)
    monkeypatch.setattr(lesson_encoder, "encode", lambda text: [1.] + [0.] * 383)
    obj = approve(record(), reviewer)
    assert run_one()
    labels = []
    for split, family in (("development", "dev-family"), ("heldout", "heldout-family")):
        for protocol in ("HTTP/1", "HTTP/2"):
            packet = snapshot(protocol)
            packet["impact"]["failed"] = 3 if split == "development" else 4
            result = read(create_job(packet))
            assert result["lessons"] == []
            labels.append({"lookup_id": result["lookup_id"], "split": split, "family": family,
                           "relevant": [str(obj.pk)] if protocol == "HTTP/1" else []})
    out = StringIO()
    call_command("lessons", "export-ranks", stdout=out)
    ranks = [json.loads(line) for line in out.getvalue().splitlines()]
    assert len(ranks) == 4 and all("relevant" not in row for row in ranks)
    report = evaluate(ranks, labels)
    assert report["heldout"]["hybrid"]["recall_at_3"] == report["heldout"]["text"]["recall_at_3"] == 1
    assert report["heldout"]["hybrid"]["false_suggestions"] == 0
    assert report["cosine_threshold"] is None  # lexical matches reproduce all positives


def test_hybrid_fusion_encoder_failure_and_inflight_revocation(reviewer, settings, monkeypatch):
    if not vector_available():
        pytest.skip("requires the pgvector database profile")
    settings.LESSON_VECTOR_ENABLED = True
    settings.LESSON_RETRIEVAL_MODE = "on"
    settings.LESSON_VECTOR_MIN_SIMILARITY = ""
    vector = [1.] + [0.] * 383
    monkeypatch.setattr(lesson_encoder, "validate_length", lambda text: None)
    monkeypatch.setattr(lesson_encoder, "encode", lambda text: vector)
    obj = approve(record(), reviewer)
    assert run_one()
    assert LessonEmbeddingJob.objects.get(version=obj).status == "complete"
    job = create_job()
    result = read(job)
    detail = LessonLookup.objects.get(pk=result["lookup_id"]).details
    assert result["mode"] == "hybrid" and result["lessons"][0]["lesson_version_id"] == f"lesson:{obj.pk}"
    assert detail["ranks"][str(obj.pk)]["vector"] == 1
    assert detail["missing_embeddings"] == 0

    def offline(_):
        raise lesson_encoder.EncoderUnavailable("simulated")
    monkeypatch.setattr(lesson_encoder, "encode", offline)
    result = read(create_job())
    assert result["mode"] == "text_only" and len(result["lessons"]) == 1
    assert LessonLookup.objects.get(pk=result["lookup_id"]).details["encoder_error"] == "encoder_unavailable"
    revoked = approve(record("second"), reviewer)

    def revoke_while_embedding(_):
        transition(revoked.lesson_id, 1, "revoked", reviewer, "withdrawn while the worker is running")
        return vector

    assert run_one(encoder=revoke_while_embedding)
    assert LessonEmbeddingJob.objects.get(version=revoked).status == "cancelled"
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM persistence_lessonembeddingjob WHERE embedding IS NOT NULL")
        assert cursor.fetchone()[0] == 1


def test_pinned_encoder_produces_unit_vectors_and_ranks_related_text(settings, reviewer):
    if not (Path(settings.LESSON_ENCODER_DIR) / "manifest.json").is_file():
        pytest.skip("install the pinned offline MiniLM artifacts to run the encoder smoke")
    pytest.importorskip("onnxruntime")
    same = lesson_encoder.encode("Inspect the ledger connection pool for queue overflow")
    related = lesson_encoder.encode("Check ledger queue overflow and connection limits")
    other = lesson_encoder.encode("The orchard produces green apples in the fall")
    assert len(same) == 384 and sum(x*x for x in same) == pytest.approx(1., abs=1e-5)
    assert sum(x*y for x,y in zip(same, related)) > sum(x*y for x,y in zip(same, other))
    with pytest.raises(ValueError, match="256-wordpiece"):
        lesson_encoder.validate_length("overflow " * 300)
    if vector_available():
        settings.LESSON_VECTOR_ENABLED = True
        settings.LESSON_RETRIEVAL_MODE = "on"
        for role, kind in (("investigator", "diagnostic"), ("planner", "verification")):
            version = approve(record("real-" + kind, kind=kind), reviewer)
            assert run_one()
            result = read(create_job(task=role))
            assert result["mode"] == "hybrid"
            assert result["lessons"][0]["lesson_version_id"] == f"lesson:{version.pk}"
            ranks = LessonLookup.objects.get(pk=result["lookup_id"]).details["ranks"]
            assert ranks[str(version.pk)]["vector"] == 1


def test_interrupted_vector_rollout_uses_scoped_text_and_requeues_embedding(reviewer, settings, monkeypatch):
    if not vector_available():
        pytest.skip("requires pgvector")
    settings.LESSON_VECTOR_ENABLED = True
    settings.LESSON_RETRIEVAL_MODE = "on"
    monkeypatch.setattr(lesson_encoder, "validate_length", lambda text: None)
    monkeypatch.setattr(lesson_encoder, "encode", lambda text: [1.] + [0.] * 383)
    version = approve(record(), reviewer)
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE persistence_lessonembeddingjob RENAME COLUMN embedding TO pending_migration")
    assert run_one()
    embedding_job = LessonEmbeddingJob.objects.get(version=version)
    assert embedding_job.status == "queued" and embedding_job.lease_token is None
    assert embedding_job.error == "vector_schema_unavailable"
    result = read(create_job())
    assert result["mode"] == "text_only" and len(result["lessons"]) == 1
    assert LessonLookup.objects.get(pk=result["lookup_id"]).details["store_error"]
    assert read(create_job(snapshot(scope="other")))["lessons"] == []
