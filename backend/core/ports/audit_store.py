from __future__ import annotations

from typing import Protocol, Sequence

from core.domain.events import NewEvent, StoredEvent


class ConcurrencyError(Exception):
    """Another writer appended to the stream first. Reload the stream and decide again."""

    def __init__(self, stream_id: str, expected_version: int) -> None:
        super().__init__(f"stream {stream_id!r} is no longer at version {expected_version}")
        self.stream_id = stream_id
        self.expected_version = expected_version


class AuditStore(Protocol):
    """Append-only event streams. State is rebuilt by reading a stream from version 1."""

    def append(self, stream_id: str, expected_version: int, events: Sequence[NewEvent]) -> Sequence[StoredEvent]:
        """Append events after `expected_version` (0 for a new stream), all or nothing.

        Raises ConcurrencyError when the stream has moved on.
        """
        ...

    def load(self, stream_id: str, after_version: int = 0) -> Sequence[StoredEvent]:
        """Events of one stream in version order."""
        ...

    def stream_version(self, stream_id: str) -> int:
        """Current version of a stream; 0 when it does not exist."""
        ...
