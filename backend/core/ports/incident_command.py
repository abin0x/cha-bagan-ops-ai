from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence

from core.domain.events import StoredEvent


class IncidentCommand(Protocol):
    """Driving port: what the API and the operator interface may ask to be done to an incident.

    Every command names its actor and takes its remaining arguments as one mapping: the
    fields of the request, the caller's role and the idempotency key. A command either
    appends events to the incident's stream and returns the incident as it then stands,
    with the receipt of the command, or raises a domain error; it never edits stored
    state in place.

    Planning has no command: confirming an attribution queues it and the worker carries
    it out. A person may then edit the values of the proposed plan before its release;
    the edit is kept with the plan as a correction.
    """

    def start_investigation(self, dataset_id: str, actor: str, request: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def confirm_attribution(self, incident_id: str, actor: str, decision: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def edit_plan(self, incident_id: str, actor: str, request: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def execute_action(self, incident_id: str, actor: str, request: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def decide_approval(self, incident_id: str, actor: str, decision: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def record_verification(self, incident_id: str, actor: str, verdict: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def close_incident(self, incident_id: str, actor: str, closure: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def request_route_action(self, incident_id: str, actor: str, request: Mapping[str, Any]) -> Mapping[str, Any]:
        """Ask for one action on one affected route, see it as a dry run, or approve the held
        request by its plan key. The safety chain decides at that moment."""
        ...

    def history(self, entity_id: str) -> Sequence[StoredEvent]:
        ...
