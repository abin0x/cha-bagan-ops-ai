"""The IncidentCommand port over the persisted use cases.

Each method hands its arguments to the function that already does the work in one
database transaction. Nothing is decided here: the checks, the lifecycle move and the
receipt stay where the transaction is.
"""
from adapters.persistence import guarded, handoff, recovery
from adapters.persistence.event_store import PostgresAuditStore


class DjangoIncidentCommand:
    def start_investigation(self, dataset_id, actor, request):
        return handoff.start(dataset_id, actor=actor, **request)

    def confirm_attribution(self, incident_id, actor, decision):
        return handoff.review(incident_id, actor=actor, **decision)

    def edit_plan(self, incident_id, actor, request):
        return recovery.edit_plan(incident_id, actor=actor, **request)

    def execute_action(self, incident_id, actor, request):
        return recovery.release(incident_id, actor=actor, **request)

    def decide_approval(self, incident_id, actor, decision):
        return recovery.approve_merge(incident_id, actor=actor, **decision)

    def record_verification(self, incident_id, actor, verdict):
        return recovery.acknowledge(incident_id, actor=actor, **verdict)

    def close_incident(self, incident_id, actor, closure):
        return recovery.close(incident_id, actor=actor, **closure)

    def request_route_action(self, incident_id, actor, request):
        return guarded.request_route_action(incident_id, actor=actor, **request)

    def history(self, entity_id):
        return PostgresAuditStore().load(str(entity_id))
