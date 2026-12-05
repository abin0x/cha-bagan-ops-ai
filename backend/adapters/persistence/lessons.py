"""Versioned lesson publication. Terminal versions can never become eligible again."""
import hashlib
import json
import re
from datetime import datetime

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from adapters.reasoning.workflow import SECRET

from . import lesson_encoder
from .models import HandoffIncident, Lesson, LessonEmbeddingJob, LessonTransition, LessonVersion

IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9/_.:@+*-]{0,190}\Z")
KINDS = {"diagnostic", "verification", "contingency"}
KEYS = {"key", "version", "kind", "scope", "policy", "protocol", "source_incident", "source_family",
        "title", "suggested_check", "triggers", "exclusions", "expires_at", "source_review"}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def timestamp(value):
    moment = value if isinstance(value, datetime) else parse_datetime(value)
    if not moment or timezone.is_naive(moment):
        raise ValueError("expected an offset-aware timestamp")
    return moment


def canonical_document(raw):
    if not isinstance(raw, dict) or set(raw) - KEYS:
        raise ValueError("unknown lesson fields")
    row = dict(raw)
    for key in ("key", "kind", "scope", "policy", "protocol", "source_incident", "source_family"):
        value = row.get(key)
        if key == "protocol" and value == "*":
            continue
        if not isinstance(value, str) or not IDENTITY.fullmatch(value):
            raise ValueError(f"invalid or missing {key}")
    if not re.fullmatch(r"[-\w]{1,100}", row["key"], re.ASCII) or row["kind"] not in KINDS:
        raise ValueError("invalid lesson key or kind")
    if (len(row["protocol"]) > 40 or len(row["policy"]) > 128 or row["policy"] == "*"
            or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", row["scope"])):
        raise ValueError("supply an exact policy and service scope")
    if type(row.get("version")) is not int or not 1 <= row["version"] <= 2147483647:
        raise ValueError("supply a positive version")
    for key in ("title", "suggested_check"):
        val = row.get(key)
        if not isinstance(val, str) or not 1 <= len(val.strip()) <= 500:
            raise ValueError(f"invalid {key}")
        row[key] = " ".join(val.split())
    for key in ("triggers", "exclusions"):
        vals = row.get(key)
        if (not isinstance(vals, list) or len(vals) > 16 or any(not isinstance(v, str)
                or not IDENTITY.fullmatch(v) for v in vals)):
            raise ValueError(f"invalid {key}")
        row[key] = sorted(set(vals))
    if not row["triggers"] or set(row["exclusions"]) & set(row["triggers"]):
        raise ValueError("supply observed triggers disjoint from exclusions")
    if row.get("expires_at") is not None:
        row["expires_at"] = timestamp(row["expires_at"]).isoformat()
    if "source_review" in row:
        review = row["source_review"]
        if (not isinstance(review, dict) or not {"revision", "digest", "actor"} <= set(review)
                or set(review) - {"revision", "digest", "actor", "dataset"}
                or ("dataset" in review and not isinstance(review["dataset"], str))
                or type(review["revision"]) is not int or not isinstance(review["actor"], str)
                or not isinstance(review["digest"], str) or not re.fullmatch(r"[0-9a-f]{64}", review["digest"])):
            raise ValueError("invalid source review reference")
    text = " ".join([row["title"], row["suggested_check"], *row["triggers"], *row["exclusions"]])
    if SECRET.search(text):
        raise ValueError("redact credentials and personal contacts from lesson text before import")
    return row, text


@transaction.atomic
def import_candidate(document, actor):
    row, text = canonical_document(document)
    lesson, _ = Lesson.objects.get_or_create(key=row["key"], defaults={"scope": row["scope"]})
    lesson = Lesson.objects.select_for_update().get(pk=lesson.pk)
    if lesson.scope != row["scope"]:
        raise ValueError("a lesson key already belongs to another scope")
    version, created = LessonVersion.objects.get_or_create(lesson=lesson, version=row["version"], defaults={
        "document": row, "text": text, "digest": digest(row), "kind": row["kind"], "policy": row["policy"],
        "protocol": row["protocol"], "source_incident": row["source_incident"], "source_family": row["source_family"],
        "expires_at": row.get("expires_at"),
    })
    if version.digest != digest(row):
        raise ValueError("conflicting contents for existing lesson version")
    if created:
        LessonTransition.objects.create(version=version, actor=actor.get_username(), state="candidate", reason="import")
    return version


@transaction.atomic
def draft_from_review(incident_id, *, key, number, family, actor):
    incident = HandoffIncident.objects.select_for_update().get(pk=incident_id)
    if not (actor.is_active and (actor.is_superuser or actor.groups.filter(
            name__in=("sre", f"owner:{incident.scope}")).exists())):
        raise PermissionError("scoped access to this incident is required")
    review = incident.review or {}
    proof = (review.get("lesson") or {}).get("signature") or {}
    if (review.get("decision") != "correct" or review.get("evidence_digest") != incident.evidence_digest
            or not review.get("actor") or not proof.get("fields") or not proof.get("policy")):
        raise ValueError("a named, evidence-backed correction with a verified configuration field is required")
    fields = sorted({identity[-1] for identity in proof["fields"]})
    protocol = incident.packet.get("protocol")
    if not protocol:
        raise ValueError("protocol is unavailable for this correction")
    return import_candidate({
        "key": key, "version": number, "scope": incident.scope, "policy": proof["policy"], "protocol": protocol,
        "source_incident": str(incident.pk), "source_family": family, "kind": "diagnostic",
        "source_review": {"revision": review["finding_revision"], "digest": review["evidence_digest"],
                          "actor": review["actor"], "dataset": incident.dataset_id},
        "title": f"Investigate {proof['mechanism'].replace('_', ' ')}",
        "suggested_check": f"Check a current metric and linked log or span before attributing the change to {', '.join(fields)}.",
        "triggers": ["impact:errors", *(f"field:{field}" for field in fields)], "exclusions": [],
    }, actor)


def can_promote(actor, scope):
    return (actor.is_active and actor.has_perm("persistence.promote_lesson") and
            (actor.is_superuser or actor.groups.filter(name__in=("sre", f"owner:{scope}")).exists()))


@transaction.atomic
def expire_due():
    due = (LessonVersion.objects.select_for_update(skip_locked=True).filter(state="approved", expires_at__lte=timezone.now())
           .order_by("expires_at", "pk")[:32])
    count = 0
    for version in due:
        version.state = "expired"
        version.save(update_fields=["state"])
        LessonTransition.objects.create(version=version, state="expired", actor="lesson-worker", reason="expiry reached")
        count += 1
    return count


def transition(key, number, state, actor, reason):
    if state not in ("approved", "revoked") or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 320:
        raise ValueError("approval or revocation requires a reason of up to 320 characters")
    version = LessonVersion.objects.select_related("lesson").get(lesson_id=key, version=number)
    if not can_promote(actor, version.lesson.scope):
        raise PermissionError("scoped lesson promotion permission required")
    if state == "approved" and version.state == "candidate":
        try:
            lesson_encoder.validate_length(version.text)
        except lesson_encoder.EncoderUnavailable:
            # A byte upper bound (+ CLS/SEP) is conservative even without the pinned tokenizer.
            if len(version.text.encode("utf-8")) + 2 > lesson_encoder.MAX_TOKENS:
                raise ValueError("install the pinned tokenizer to validate this longer procedure")
    with transaction.atomic():
        Lesson.objects.select_for_update().get(pk=key)
        version = LessonVersion.objects.select_for_update().get(pk=version.pk)
        if state == version.state:
            return version
        if state == "approved":
            if version.state != "candidate" or (version.expires_at and version.expires_at <= timezone.now()):
                raise ValueError("only an unexpired candidate can be approved")
            active = LessonVersion.objects.filter(lesson_id=key, state="approved").first()
            if active:
                if active.version >= number:
                    raise ValueError("new version must increase")
                active.state = "superseded"
                active.save(update_fields=["state"])
                LessonTransition.objects.create(version=active, actor=actor.get_username(), state="superseded", reason=reason)
            version.approved_at = timezone.now()
            LessonEmbeddingJob.objects.get_or_create(version=version, profile=lesson_encoder.PROFILE,
                                                     defaults={"digest": version.digest})
        version.state = state
        version.save(update_fields=["state", "approved_at"])
        LessonTransition.objects.create(version=version, actor=actor.get_username(), state=state, reason=reason)
        return version
