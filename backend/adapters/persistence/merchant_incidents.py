"""Open independent, service-authorized merchant investigations from pinned, policy-qualified measurements."""
from uuid import uuid5

from adapters.persistence.models import HandoffIncident, ReasoningJob


def merchant_projection(incident, *, detail=True):
    """Expose the linked merchant's counters, retaining internal decisions in the operator projection."""
    scope = incident.packet["investigation_scope"]
    measure = next(item for item in incident.packet["merchant_impact"] if item["merchant"] == scope["merchant"])
    impact = {key: measure[key] for key in ("failed", "eligible", "coverage", "window_start", "window_end")}
    result = {"id": str(incident.pk), "scope": incident.scope, "investigation_scope": scope, "state": incident.state,
              "cutoff": incident.packet["cutoff"], "impact": impact, "merchant_readonly": True}
    if detail:
        policy = {key: measure["policy"][key] for key in ("objective", "min_eligible", "min_coverage")}
        result["merchant_impact"] = [{**impact, "merchant": scope["merchant"], "policy": policy,
                                      "policy_status": measure["policy_status"]}]
        result["evidence"] = [{"id": row["id"], "name": row["name"], "at": row.get("at"), "value": row.get("value"),
                               "outcome": row["labels"].get("outcome")}
                              for row in incident.packet["evidence"] if row["id"] in measure["source_ids"]
                              and row["kind"] == "metric" and row.get("labels", {}).get("merchant") == scope["merchant"]]
    return result


def open_merchant_investigations(parent):
    """Called inside the finishing worker transaction while the parent projection is locked."""
    from adapters.persistence.handoff import ROUTING_POLICY, _digest, _priority, _record, change_phase

    if parent.state != "NO_INCIDENT" or parent.packet.get("linked_parent"):
        return
    links = []
    for measure in parent.packet.get("merchant_impact", []):
        if measure["policy_status"] != "breached":
            continue
        merchant = measure["merchant"]
        scope = {"kind": "merchant", "service": parent.scope, "merchant": merchant}
        key = uuid5(parent.id, f"merchant:{merchant}")
        source_ids = set(measure["source_ids"])
        records = [r for r in parent.packet["evidence"] if r["id"] in source_ids
                   and r.get("labels", {}).get("merchant") == merchant]
        if not source_ids or len(records) != len(source_ids):
            continue
        impact = {k: measure[k] for k in ("eligible", "failed", "coverage", "window_start", "window_end")}
        impact.update(objective=measure["policy"]["objective"], excluded=0)
        fact = {"id": "impact:merchant", "kind": "impact", "source": "merchant-payment-counters", **impact}
        question = "Which current change explains failures for this merchant? Collect merchant-scoped traces or change evidence."
        packet = {"dataset_id": parent.dataset_id, "scope": parent.scope, "cutoff": parent.packet["cutoff"],
                  "linked_parent": str(parent.id), "investigation_scope": scope,
                  "verification_target": {"scope": parent.scope, "merchants": [merchant], "source": "observed merchant counters",
                                          "policies": {merchant: measure["policy"]}},
                  "merchant_impact": [measure], "directory": parent.packet["directory"], "impact": impact,
                  "evidence": [fact, *records], "gaps": [question]}
        rules = parent.packet.get("mode") == "rules"
        if rules:
            packet.update(mode="rules", rules_finding={"status": "needs_evidence", "summary": "The merchant SLO breached.",
                          "owner": "", "evidence_ids": [fact["id"], *sorted(source_ids)], "change_ids": [],
                          "alternative": "", "missing_evidence": question})
        priority = _priority(impact)
        child, created = HandoffIncident.objects.get_or_create(pk=key, defaults={
            "dataset_id": parent.dataset_id, "scope": parent.scope, "priority": priority,
            "packet": packet, "evidence_digest": _digest(packet), "usage": {} if rules else {"routing_policy": ROUTING_POLICY}})
        links.append({"incident_id": str(child.pk), "merchant": merchant, "state_at_open": "INVESTIGATING"})
        if created:
            change_phase(child, "INVESTIGATING")
            child.save(update_fields=["state"])
            ReasoningJob.objects.create(incident=child, task="investigator", input_revision=0, priority=priority)
            _record(child, "investigation_queued", "merchant-policy", {
                "parent": str(parent.pk), "scope": scope, "policy": measure["policy"], "evidence_digest": child.evidence_digest})
            _record(parent, "merchant_investigation_opened", "merchant-policy", {**links[-1], "measurement": measure})
    if links and links != parent.usage.get("merchant_investigations"):
        parent.usage["merchant_investigations"] = links
        parent.save(update_fields=["usage"])
