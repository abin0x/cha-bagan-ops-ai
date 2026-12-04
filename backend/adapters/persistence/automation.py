"""Named operator stops and admission checks shared by API and worker replicas."""

from django.db import transaction
from django.utils import timezone

from adapters.persistence.models import AutomationControl, EventRecord, HandoffIncident


SWITCH = "kill-switch"


class ControlError(ValueError):
    def __init__(self, code, status, message):
        self.code = code
        self.status = status
        super().__init__(message)


def _config(lock=False):
    rows = AutomationControl.objects.select_for_update() if lock else AutomationControl.objects
    if lock:
        row, _ = rows.get_or_create(name=SWITCH)
        return row
    return rows.filter(name=SWITCH).first()


def paused(incident=None, *, lock=False):
    if incident is not None and incident.automation_paused:
        return True
    row = _config(lock=lock)
    return bool(row and row.active)


def binding(incident, *, lock=False):
    row = _config(lock=lock)
    return {"kill_switch_version": row.version if row else 0, "incident_control_version": incident.control_version}


def snapshot(incident_id=None):
    if incident_id is None:
        row = _config()
        return {"active": bool(row and row.active), "version": row.version if row else 0}
    row = HandoffIncident.objects.get(pk=incident_id)
    return {"active": row.automation_paused, "version": row.control_version, "effective_stop": paused(row)}


def change(*, active, version, actor, role, rationale, incident_id=None):
    if role != "sre":
        raise ControlError("forbidden", 403, "Automation controls require a named SRE.")
    if type(active) is not bool or type(version) is not int or version < 0:
        raise ControlError("invalid-field", 422, "Use a boolean active value and the displayed control version.")
    if not isinstance(rationale, str) or not 0 < len(rationale.strip()) <= 2000:
        raise ControlError("invalid-field", 422, "Record the reason for stopping or resuming automation.")
    if incident_id is None:
        with transaction.atomic():
            row = _config(lock=True)
            if row.version != version:
                raise ControlError("stale-revision", 409, "The control changed. Reload its current version.")
            if row.active != active:
                row.active = active
                row.version += 1
                row.save(update_fields=["active", "version"])
                EventRecord.objects.create(stream_id=f"control:{SWITCH}", version=row.version,
                                           type="kill_switch_changed", actor=actor, occurred_at=timezone.now(),
                                           payload={"active": active, "role": role, "rationale": rationale.strip()})
            return {"active": row.active, "version": row.version}

    from adapters.persistence.handoff import _incident, _record

    with transaction.atomic():
        row = _incident(incident_id, lock=True)
        if row.control_version != version:
            raise ControlError("stale-revision", 409, "The control changed. Reload its current version.")
        if row.automation_paused != active:
            row.automation_paused = active
            row.control_version += 1
            row.save(update_fields=["automation_paused", "control_version"])
            _record(row, "operator_takeover_changed", actor,
                    {"active": active, "role": role, "rationale": rationale.strip(), "version": row.control_version})
        return {"active": row.automation_paused, "version": row.control_version, "effective_stop": paused(row)}
