"""Database tables. These classes never leave this package: the core sees dataclasses."""
import uuid

from django.db import models
from django.utils import timezone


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
    openai_configured = models.BooleanField(null=True)


class AutomationControl(models.Model):
    """The shared kill switch for all API and worker replicas."""

    name = models.CharField(max_length=24, primary_key=True)
    active = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=0)


class HandoffIncident(models.Model):
    """Current projection. Findings, reviews and proposals are also immutable stream events."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dataset_id = models.CharField(max_length=200)
    scope = models.CharField(max_length=200, db_index=True)
    packet = models.JSONField()
    evidence_digest = models.CharField(max_length=64)
    state = models.CharField(max_length=24)
    priority = models.CharField(max_length=2)
    finding_revision = models.PositiveIntegerField(default=0)
    finding = models.JSONField(null=True)
    review = models.JSONField(null=True)
    proposal = models.JSONField(null=True)
    usage = models.JSONField(default=dict)
    automation_paused = models.BooleanField(default=False)
    control_version = models.PositiveIntegerField(default=0)
    autonomy_level = models.CharField(max_length=2, null=True, blank=True)   # None: the policy's level
    autonomy_version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)


class ControlledRecovery(models.Model):
    """One isolated execution of an exact reviewed proposal, with a durable worker lease."""

    incident = models.OneToOneField(HandoffIncident, on_delete=models.CASCADE, related_name="controlled_recovery")
    effect_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    plan_revision = models.PositiveIntegerField()
    plan_digest = models.CharField(max_length=64)
    details = models.JSONField(default=dict)
    next_poll_at = models.DateTimeField(null=True, db_index=True)
    lease_token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)


class ReasoningJob(models.Model):
    """The unique reviewed revision identifies one logical unit of work across retries."""

    incident = models.ForeignKey(HandoffIncident, related_name="jobs", on_delete=models.CASCADE)
    task = models.CharField(max_length=16)
    input_revision = models.PositiveIntegerField()
    priority = models.CharField(max_length=2)
    status = models.CharField(max_length=16, default="queued")
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    queued_at = models.DateTimeField(auto_now_add=True)
    lease_token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)
    error_code = models.CharField(max_length=80, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["incident", "task", "input_revision"], name="handoff_job_unique")
        ]
        indexes = [models.Index(fields=["status", "priority", "available_at"], name="handoff_job_ready")]


class HandoffReceipt(models.Model):
    actor = models.CharField(max_length=200)
    route = models.CharField(max_length=100)
    key = models.CharField(max_length=200)
    digest = models.CharField(max_length=64)
    incident = models.ForeignKey(HandoffIncident, null=True, on_delete=models.CASCADE)
    event_seq = models.PositiveIntegerField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["actor", "route", "key"], name="handoff_receipt_unique")
        ]


class GuardedAction(models.Model):
    """An action on one object, decided by the safety chain each time it is looked at.
    Held until a named human approves exactly it or the incident's level allows it; an
    approval request older than the policy's limit escalates and never runs."""

    incident = models.ForeignKey(HandoffIncident, on_delete=models.CASCADE, related_name="guarded_actions")
    effect_key = models.CharField(max_length=64, unique=True)   # the incident, the action and its arguments
    action = models.CharField(max_length=64)
    target = models.CharField(max_length=300)
    arguments = models.JSONField(default=dict)
    status = models.CharField(max_length=16)                    # held | executed | escalated
    requested_by = models.CharField(max_length=200)
    requested_role = models.CharField(max_length=16)
    requested_at = models.DateTimeField()
    acknowledged = models.JSONField(default=list)               # holds the requester named
    approved_by = models.CharField(max_length=200, blank=True)
    approved_role = models.CharField(max_length=16, blank=True)
    details = models.JSONField(default=dict)                    # dry run, the chain's answer, the result


class SimulatedRoute(models.Model):
    """The simulated cluster: the state of each route the simulated adapter was asked to
    change, and the result kept under each idempotency key it applied."""

    target = models.CharField(max_length=300, primary_key=True)
    state = models.JSONField(default=dict)
    applied = models.JSONField(default=dict)
