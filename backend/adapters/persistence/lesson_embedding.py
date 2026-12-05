"""Lease model work before inference and publish only against the approved version."""
import json
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import ProgrammingError, connection, transaction
from django.utils import timezone

from . import lesson_encoder
from .lesson_schema import optional_schema_missing
from .models import LessonEmbeddingJob, LessonVersion


def run_one(*, encoder=None):
    if not settings.LESSON_VECTOR_ENABLED:
        return False
    now = timezone.now()
    with transaction.atomic():
        job = (LessonEmbeddingJob.objects.select_for_update(skip_locked=True)
               .filter(status__in=["queued", "running"], ready_at__lte=now, profile=lesson_encoder.PROFILE)
               .order_by("ready_at", "pk").first())
        if job is None:
            return False
        lease = uuid.uuid4()
        job.status, job.lease_token, job.ready_at = "running", lease, now + timedelta(minutes=3)
        job.attempts += 1
        job.save(update_fields=["status", "lease_token", "ready_at", "attempts"])
    version = job.version
    vector, error = None, ""
    if version.state == "approved" and (not version.expires_at or version.expires_at > now):
        try:
            vector = (encoder or lesson_encoder.encode)(version.text)
            if len(vector) != lesson_encoder.DIMENSIONS:
                raise ValueError("unexpected dimensions")
            serialized = json.dumps(vector, allow_nan=False)
        except (lesson_encoder.EncoderUnavailable, ValueError) as exc:
            error = type(exc).__name__
    with transaction.atomic():
        current = LessonVersion.objects.select_for_update().get(pk=version.pk)
        job = LessonEmbeddingJob.objects.select_for_update().get(pk=job.pk)
        if job.lease_token != lease or job.ready_at <= timezone.now():
            return True
        if current.state != "approved" or current.digest != job.digest or (current.expires_at and current.expires_at <= timezone.now()):
            job.status = "cancelled"
        elif error:
            job.status = "queued"
        elif vector is not None:
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute("UPDATE persistence_lessonembeddingjob SET embedding=%s::vector WHERE id=%s",
                                   [serialized, job.pk])
                job.status = "complete"
            except ProgrammingError as exc:
                if not optional_schema_missing(exc):
                    raise
                error = "vector_schema_unavailable"
        else:
            job.status = "cancelled"
        if error and job.status != "cancelled":
            job.status = "failed" if job.attempts >= 5 else "queued"
            job.ready_at = timezone.now() + timedelta(seconds=min(300, 2 ** job.attempts))
        job.error, job.lease_token = error, None
        job.save(update_fields=["status", "ready_at", "error", "lease_token"])
    return True
