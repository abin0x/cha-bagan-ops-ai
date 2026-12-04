"""Strict wire shapes and grounding checks shared by the hosted adapter and reviewer."""
from datetime import datetime


class ReasoningFailure(ValueError):
    def __init__(self, code: str, metadata=None):
        super().__init__(code)
        self.code = code
        self.metadata = metadata or {}
        self.retryable = code in {
            "provider_timeout", "provider_connectivity", "provider_rate_limited", "provider_unavailable",
        }


def _object(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


TEXT = {"type": "string"}
IDS = {"type": "array", "items": TEXT}
COMMON = {"summary": TEXT, "evidence_ids": IDS, "change_ids": IDS, "missing_evidence": TEXT}
SCHEMAS = {
    "investigator": _object({
        **COMMON,
        "status": {"type": "string", "enum": ["finding", "needs_evidence"]},
        "owner": TEXT,
        "alternative": TEXT,
    }),
    "planner": _object({
        **COMMON,
        "status": {"type": "string", "enum": ["proposal", "needs_evidence"]},
        "action": {"type": "string", "enum": ["propose_revert", "request_evidence"]},
        "target": TEXT,
        "expected_signal": TEXT,
        "verification": TEXT,
        "rollback": TEXT,
    }),
}


def _check_fields(task, value):
    fields = SCHEMAS[task]["properties"]
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ReasoningFailure("invalid_output_fields")
    for key, spec in fields.items():
        item = value[key]
        if spec["type"] == "array":
            if (not isinstance(item, list) or len(item) > 40
                    or not all(isinstance(i, str) and 0 < len(i) <= 160 for i in item)
                    or len(set(item)) != len(item)):
                raise ReasoningFailure("invalid_citations")
        elif (not isinstance(item, str) or len(item) > 1600
              or ("enum" in spec and item not in spec["enum"])):
            raise ReasoningFailure("invalid_output_value")


def _check_current_changes(rows, selected, cutoff):
    if not selected:
        return
    decision_time = datetime.fromisoformat(cutoff)
    applied = {}
    for record_id, row in rows.items():
        if row.get("kind") != "change" or row.get("source") != "git":
            continue
        field = tuple(row.get(key) for key in ("repository", "path", "object_kind", "object_name", "field"))
        try:
            synced = datetime.fromisoformat(row["synced_at"])
            if synced <= decision_time and all(field):
                applied[record_id] = field, synced
        except (KeyError, ValueError, TypeError):
            continue
    for record_id in selected:
        if record_id not in applied:
            raise ReasoningFailure("change_not_applied")
        field, synced = applied[record_id]
        # Two versions synced at the same instant have no provable ordering either.
        if any(other != record_id and other_field == field and other_time >= synced
               for other, (other_field, other_time) in applied.items()):
            raise ReasoningFailure("superseded_or_ambiguous_change")


def _references(value, context):
    rows = {row["id"]: row for row in context["evidence"]}
    cited = set(value["evidence_ids"])
    changes = set(value["change_ids"])
    if not cited <= rows.keys() or not changes <= cited:
        raise ReasoningFailure("unknown_evidence")
    _check_current_changes(rows, changes, context["cutoff"])
    if not value["summary"].strip():
        raise ReasoningFailure("missing_summary")
    if value["status"] == "needs_evidence":
        if not value["missing_evidence"].strip() or changes:
            raise ReasoningFailure("missing_evidence_question")
    elif not changes or value["missing_evidence"].strip():
        raise ReasoningFailure("unsupported_change")
    return rows


def validate_finding(value, context):
    """Validate either a role result or a human correction against the exact snapshot."""
    _check_fields("investigator", value)
    rows = _references(value, context)
    if value["status"] == "finding":
        cited = [rows[i] for i in value["evidence_ids"]]
        if not any(row["kind"] == "impact" and all(row.get(k) == v for k, v in context["impact"].items())
                   for row in cited):
            raise ReasoningFailure("missing_impact_citation")
        affected = {context["scope"]} | {rows[i].get("object_name") for i in value["change_ids"]}
        owners = {s["owner"] for s in context.get("directory", []) if s["service"] in affected}
        if value["owner"] not in owners or not value["alternative"].strip():
            raise ReasoningFailure("unsupported_owner_or_alternative")
        if not any(row["kind"] in {"metric", "log", "span"} for row in cited):
            raise ReasoningFailure("missing_symptom_evidence")
    return dict(value)


def validate_plan(value, context):
    _check_fields("planner", value)
    rows = _references(value, context)
    revision = context.get("finding_revision")
    finding = context.get("reviewed_finding") or {}
    if type(revision) is not int or revision < 1 or finding.get("status") != "finding":
        raise ReasoningFailure("review_required")
    result = {**value, "finding_revision": revision, "patch": []}
    if value["status"] == "needs_evidence":
        if value["action"] != "request_evidence" or value["target"]:
            raise ReasoningFailure("invalid_plan_action")
        return result
    if value["action"] != "propose_revert" or not set(value["change_ids"]) <= set(finding["change_ids"]):
        raise ReasoningFailure("unreviewed_change")
    if not all(value[key].strip() for key in ("target", "verification", "expected_signal", "rollback")):
        raise ReasoningFailure("incomplete_plan")
    # Reconstruct exact proposed field values from reviewed records; model text cannot supply a patch.
    target_revision = None
    seen_fields = set()
    for change_id in value["change_ids"]:
        row = rows[change_id]
        keys = ("repository", "path", "object_kind", "object_name", "commit_sha", "field")
        if (not all(row.get(k) for k in keys)
                or row.get("previous_value") is None or row.get("current_value") is None):
            raise ReasoningFailure("incomplete_change_record")
        identity = tuple(row[k] for k in keys[:-1])
        if (row["object_name"] != value["target"] or row["field"] in seen_fields
                or (target_revision is not None and target_revision != identity)):
            raise ReasoningFailure("target_mismatch")
        target_revision = identity
        seen_fields.add(row["field"])
        result["patch"].append({
            "change_id": change_id, "target": row["object_name"], "field": row["field"],
            "from_value": row["current_value"], "to_value": row["previous_value"],
            "base_revision": row["commit_sha"], "repository": row["repository"],
            "path": row["path"], "object_kind": row["object_kind"],
        })
    return result
