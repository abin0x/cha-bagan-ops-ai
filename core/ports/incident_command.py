from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence

from core.domain.events import StoredEvent


class IncidentCommand(Protocol):
    """Driving port: what the API and the operator interface may ask the core to do.

    Every command names its actor. A command either appends events to the incident's
    stream or raises a domain error; it never edits stored state in place.
    """

    def confirm_attribution(self, incident_id: str, actor: str, decision: Mapping[str, Any]) -> Sequence[StoredEvent]:
        ...

    def propose_plan(self, incident_id: str, actor: str) -> Sequence[StoredEvent]:
        ...

    def decide_approval(self, incident_id: str, actor: str, decision: Mapping[str, Any]) -> Sequence[StoredEvent]:
        ...

    def execute_action(self, incident_id: str, actor: str, request: Mapping[str, Any]) -> Sequence[StoredEvent]:
        ...

    def record_verification(self, incident_id: str, actor: str) -> Sequence[StoredEvent]:
        ...

    def close_incident(self, incident_id: str, actor: str, note: str) -> Sequence[StoredEvent]:
        ...

    def history(self, entity_id: str) -> Sequence[StoredEvent]:
        ...
