"""Contract of the AuditStore port, run against every adapter that implements it."""
from datetime import datetime, timedelta, timezone

import pytest

from adapters.persistence.event_store import MemoryAuditStore, PostgresAuditStore
from adapters.persistence.models import EventRecord
from core.domain.events import NewEvent
from core.ports.audit_store import ConcurrencyError

BST = timezone(timedelta(hours=6))
AT = datetime(2026, 12, 3, 2, 5, tzinfo=BST)


def event(kind, **payload):
    return NewEvent(type=kind, actor="platform", occurred_at=AT, payload=payload)


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def store(request):
    if request.param == "postgres":
        request.getfixturevalue("db")
        return PostgresAuditStore()
    return MemoryAuditStore()


def test_new_stream_starts_at_version_zero(store):
    assert store.stream_version("INC-1") == 0
    assert list(store.load("INC-1")) == []


def test_append_assigns_gapless_versions_and_keeps_order(store):
    stored = store.append("INC-1", 0, [event("incident_detected"), event("indicator_computed", burn=142)])
    assert [e.version for e in stored] == [1, 2]
    store.append("INC-1", 2, [event("cause_attributed")])
    loaded = store.load("INC-1")
    assert [(e.version, e.type) for e in loaded] == [
        (1, "incident_detected"),
        (2, "indicator_computed"),
        (3, "cause_attributed"),
    ]
    assert loaded[1].payload == {"burn": 142}
    assert store.stream_version("INC-1") == 3


def test_stale_writer_is_refused_and_nothing_is_written(store):
    store.append("INC-1", 0, [event("incident_detected")])
    with pytest.raises(ConcurrencyError):
        store.append("INC-1", 0, [event("plan_proposed"), event("approval_requested")])
    assert [e.type for e in store.load("INC-1")] == ["incident_detected"]


def test_streams_are_independent(store):
    store.append("INC-1", 0, [event("incident_detected")])
    store.append("INC-2", 0, [event("incident_detected"), event("cause_declined")])
    assert store.stream_version("INC-1") == 1
    assert store.stream_version("INC-2") == 2


def test_load_after_version_returns_only_newer_events(store):
    store.append("INC-1", 0, [event("a"), event("b"), event("c")])
    assert [e.type for e in store.load("INC-1", after_version=2)] == ["c"]


def test_timestamps_keep_their_moment(store):
    store.append("INC-1", 0, [event("incident_detected")])
    assert store.load("INC-1")[0].occurred_at == AT


def test_empty_append_is_a_no_op(store):
    assert list(store.append("INC-1", 0, [])) == []
    assert store.stream_version("INC-1") == 0


@pytest.mark.db
def test_stored_events_cannot_be_changed_or_deleted(db):
    PostgresAuditStore().append("INC-1", 0, [event("incident_detected")])
    record = EventRecord.objects.get(stream_id="INC-1")
    record.type = "rewritten"
    with pytest.raises(RuntimeError):
        record.save()
    with pytest.raises(RuntimeError):
        record.delete()


@pytest.mark.db
def test_database_rejects_a_duplicate_version(db):
    from django.db import IntegrityError, transaction

    PostgresAuditStore().append("INC-1", 0, [event("incident_detected")])
    with pytest.raises(IntegrityError), transaction.atomic():
        EventRecord.objects.create(stream_id="INC-1", version=1, type="x", actor="y", occurred_at=AT)
