"""Database tables. These classes never leave this package: the core sees dataclasses."""
from django.db import models


class EventRecord(models.Model):
    """One row per domain event. Rows are only ever inserted."""

    stream_id = models.CharField(max_length=200)
    version = models.PositiveIntegerField()
    type = models.CharField(max_length=100)
    actor = models.CharField(max_length=200)
    occurred_at = models.DateTimeField()
    payload = models.JSONField(default=dict)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["stream_id", "version"], name="event_stream_version_unique"),
        ]
        ordering = ["stream_id", "version"]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise RuntimeError("events are append-only")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("events are append-only")


class WorkerHeartbeat(models.Model):
    """Last time each worker process reported in. Operational data, not incident history."""

    worker_id = models.CharField(max_length=200, unique=True)
    last_seen = models.DateTimeField()
