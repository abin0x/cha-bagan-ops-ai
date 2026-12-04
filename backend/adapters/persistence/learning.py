"""Review history may suggest where to look on a later, independently supported replay."""

from adapters.persistence.models import HandoffIncident


def correction_proof(packet, finding):
    """Build a compatibility signature and current citations from scoped technical records."""
    diagnosis = packet.get("diagnosis", {}).get("attribution", {})
    cause = diagnosis.get("cause") or {}
    if (not packet.get("learning_policy") or diagnosis.get("status") != "ATTRIBUTED"
            or finding.get("status") != "finding" or cause.get("kind") != "configuration"):
        return None
    impact = packet["impact"]
    if impact["coverage"] <= 0 or impact["eligible"] <= 0 or impact["failed"] <= 0:
        return None
    changes = {field["change_id"]: field for field in cause["fields"]}
    if not changes or set(changes) != set(finding["change_ids"]):
        return None

    rows = {row["id"]: row for row in packet["evidence"]}
    cited = set(finding["evidence_ids"])
    measured = {item for item in cited if rows.get(item, {}).get("kind") == "impact"}
    if not measured or not set(changes) <= cited:
        return None
    signals = {
        ref["id"]
        for mechanism in diagnosis["mechanisms"]
        if mechanism["id"] == cause["mechanism"] and mechanism["ongoing"]
        for ref in mechanism["evidence"]
        if ref["dataset_id"] == packet["dataset_id"] and ref["id"] in cited
        and rows.get(ref["id"], {}).get("kind") in {"metric", "log", "span"}
    }
    kinds = {rows[record_id]["kind"] for record_id in signals}
    if "metric" not in kinds or not kinds.intersection({"log", "span"}):
        return None

    identity_fields = ("source", "repository", "path", "object_kind", "object_name", "field")
    identities = []
    for record_id, field in changes.items():
        row = rows.get(record_id, {})
        identity = [row.get(key) for key in identity_fields]
        if row.get("kind") != "change" or not field["effective_at"] or not all(identity):
            return None
        identities.append(identity)
    return {
        "signature": {
            "scope": packet["scope"], "policy": packet["learning_policy"], "mechanism": cause["mechanism"],
            "entity": cause["object"], "fields": sorted(identities),
        },
        "evidence_ids": sorted(measured | signals | changes.keys()),
    }


def review_advice(packet, enabled):
    """Use the latest compatible named correction to recommend an additional review step."""
    advice = {"enabled": enabled, "decision": "review-current-evidence", "suggestion": None}
    if not enabled:
        return advice
    proof = correction_proof(packet, packet["rules_finding"])
    if not proof:
        return advice
    prior = (HandoffIncident.objects.filter(
        scope=packet["scope"], review__decision="correct",
        review__lesson__signature=proof["signature"],
    ).exclude(dataset_id=packet["dataset_id"])
        .order_by("-review__reviewed_at", "-pk").values("id", "review").first())
    if prior is None:
        return advice
    review = prior["review"]
    return {
        "enabled": True,
        "decision": "inspect-compatible-correction",
        "suggestion": {
            "source_incident_id": str(prior["id"]), "source_finding_revision": review["finding_revision"],
            "reviewed_by": review["actor"], "reviewed_at": review["reviewed_at"],
            "mechanism": proof["signature"]["mechanism"], "entity": proof["signature"]["entity"],
            "current_evidence_ids": proof["evidence_ids"],
        },
    }


def review_summary(incident, recovery):
    """Draft a post-incident review using persisted observations and decisions."""
    if not incident.review:
        return None
    finding = incident.finding or {}
    return {
        "status": "draft", "incident_state": incident.state, "impact": incident.packet["impact"],
        "evidence_ids": finding.get("evidence_ids", []), "finding": finding.get("summary"),
        "human_decision": incident.review["decision"], "reviewed_by": incident.review["actor"],
        "rationale": incident.review["rationale"],
        "recovery": {key: recovery.details[key] for key in ("applied", "verification", "closure")
                     if key in recovery.details} if recovery else None,
        "unknowns": [*incident.packet.get("gaps", []),
                     *([finding["missing_evidence"]] if finding.get("missing_evidence") else [])],
    }
