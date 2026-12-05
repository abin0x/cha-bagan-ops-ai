"""Read the original accepted command event without replaying its effects."""
from adapters.persistence.handoff import HandoffError, _scope
from adapters.persistence.models import EventRecord, HandoffReceipt


ROUTE_COMMANDS = {
    "incidents": "start", "attribution": "review", "actions": "release",
    "approvals": "h2", "verification": "acknowledgment", "closure": "closure",
}


def lookup(*, actor, services, key, incident_id=None, command=None, include_attempts=False, merchants=()):
    receipts = HandoffReceipt.objects.filter(
        actor=actor, key=key, incident__isnull=False, event_seq__isnull=False,
    )
    if services is not None:
        receipts = receipts.filter(incident_id__in=_scope(services, merchants).values("pk"))
    if incident_id is not None:
        receipts = receipts.filter(incident_id=incident_id)
    if command == "start":
        receipts = receipts.filter(route="start")
    elif command is not None:
        receipts = receipts.filter(route__startswith=f"{command}:")

    matches = list(receipts.select_related("incident").order_by("pk")[:2])
    if not matches:
        raise HandoffError("not-found", 404, "Unknown command receipt.")
    if len(matches) > 1:
        raise HandoffError("ambiguous-receipt", 409, "Filter by incident_id and command to select a receipt.")

    receipt = matches[0]
    event = EventRecord.objects.get(stream_id=str(receipt.incident_id), version=receipt.event_seq)
    if services is not None and receipt.incident.scope not in services:
        return {"key": receipt.key, "incident_id": str(receipt.incident_id), "status": "accepted",
                "accepted_at": event.occurred_at}
    result = {
        "key": receipt.key,
        "incident_id": str(receipt.incident_id),
        "command": receipt.route.partition(":")[0],
        "status": "accepted",
        "message": "The command was accepted.",
        "replayed": False,
        "event_seq": receipt.event_seq,
        "incident_version": receipt.event_seq,
        "event_type": event.type,
        "accepted_at": event.occurred_at,
        "effect_id": event.payload.get("effect_id"),
    }
    if include_attempts:
        result["attempts"] = list(EventRecord.objects.filter(stream_id=f"command-attempts:{receipt.pk}").values(
            "version", "type", "actor", "occurred_at",
        ))
    return result
