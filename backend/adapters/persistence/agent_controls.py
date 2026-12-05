"""The operator stops the agent loop checks before every step: the shared kill switch and the
takeover of one incident. Both are read fresh from PostgreSQL, so a stop pressed on either
API instance reaches a run in the worker at its next step."""
from __future__ import annotations

import uuid

from adapters.persistence import automation
from adapters.persistence.models import HandoffIncident


class IncidentControls:
    def __init__(self, incident_id: str) -> None:
        try:
            self._incident = uuid.UUID(str(incident_id))
        except (TypeError, ValueError):
            self._incident = None

    def kill_switch_active(self) -> bool:
        return automation.paused()

    def taken_over(self) -> bool:
        if self._incident is None:
            return False
        return HandoffIncident.objects.filter(pk=self._incident, automation_paused=True).exists()
