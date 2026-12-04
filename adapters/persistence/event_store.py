"""AuditStore adapters: PostgreSQL through the Django ORM, and an in-memory one for tests."""
from __future__ import annotations

import threading
from typing import Dict, List, Sequence

from django.db import IntegrityError, transaction
from django.db.models import Max

from adapters.persistence.models import EventRecord
from core.domain.events import NewEvent, StoredEvent
from core.ports.audit_store import ConcurrencyError


def _to_stored(record: EventRecord) -> StoredEvent:
    return StoredEvent(
        stream_id=record.stream_id,
        version=record.version,
        type=record.type,
        actor=record.actor,
        occurred_at=record.occurred_at,
        payload=record.payload,
    )


class PostgresAuditStore:
    """Optimistic concurrency: the unique (stream_id, version) constraint decides between
    two API instances that try to append to the same stream at the same moment."""

    def stream_version(self, stream_id: str) -> int:
        current = EventRecord.objects.filter(stream_id=stream_id).aggregate(v=Max("version"))["v"]
        return current or 0

    def append(self, stream_id: str, expected_version: int, events: Sequence[NewEvent]) -> Sequence[StoredEvent]:
        if not events:
            return []
        try:
            with transaction.atomic():
                if self.stream_version(stream_id) != expected_version:
                    raise ConcurrencyError(stream_id, expected_version)
                records = EventRecord.objects.bulk_create(
                    [
                        EventRecord(
                            stream_id=stream_id,
                            version=expected_version + offset,
                            type=event.type,
                            actor=event.actor,
                            occurred_at=event.occurred_at,
                            payload=dict(event.payload),
                        )
                        for offset, event in enumerate(events, start=1)
                    ]
                )
        except IntegrityError as exc:
            raise ConcurrencyError(stream_id, expected_version) from exc
        return [_to_stored(record) for record in records]

    def load(self, stream_id: str, after_version: int = 0) -> Sequence[StoredEvent]:
        rows = EventRecord.objects.filter(stream_id=stream_id, version__gt=after_version).order_by("version")
        return [_to_stored(record) for record in rows]


class MemoryAuditStore:
    """Same contract, no database. Used by tests and as the second adapter for this port."""

    def __init__(self) -> None:
        self._streams: Dict[str, List[StoredEvent]] = {}
        self._lock = threading.Lock()

    def stream_version(self, stream_id: str) -> int:
        return len(self._streams.get(stream_id, []))

    def append(self, stream_id: str, expected_version: int, events: Sequence[NewEvent]) -> Sequence[StoredEvent]:
        if not events:
            return []
        with self._lock:
            stream = self._streams.setdefault(stream_id, [])
            if len(stream) != expected_version:
                raise ConcurrencyError(stream_id, expected_version)
            stored = [
                StoredEvent(stream_id, expected_version + offset, e.type, e.actor, e.occurred_at, dict(e.payload))
                for offset, e in enumerate(events, start=1)
            ]
            stream.extend(stored)
            return stored

    def load(self, stream_id: str, after_version: int = 0) -> Sequence[StoredEvent]:
        return [e for e in self._streams.get(stream_id, []) if e.version > after_version]
