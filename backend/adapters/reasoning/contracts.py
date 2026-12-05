"""Strict wire shapes and grounding checks shared by the hosted adapter and reviewer."""
from datetime import datetime
from decimal import Decimal

from core.reasoning.contract import check_intent
from core.attribution.evidence import service_of_cluster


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
        "status": {"type": "string", "enum": ["finding", "needs_evidence", "no_incident"]},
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

QUERIES = ("join_logs_to_spans", "rejections_by_flag_and_config", "post_apply_signals")
QUERY_SCHEMA = _object({"name": {"type": "string", "enum": list(QUERIES)},
                        "prediction_a": TEXT, "prediction_b": TEXT})


def response_schema(task, stage=None):
    if task != "investigator" or stage != "luna":
        return SCHEMAS[task]
    return _object({**SCHEMAS[task]["properties"], "evidence_query": {"anyOf": [QUERY_SCHEMA, {"type": "null"}]}})


def _check_fields(task, value, *, statuses=None):
    fields = SCHEMAS[task]["properties"]
    actions = tuple(fields.get("action", {}).get("enum", ()))
    blocked_intent = check_intent(value, actions)
    if blocked_intent:
        raise ReasoningFailure(blocked_intent.code)
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ReasoningFailure("invalid_output_fields")
    for key, spec in fields.items():
        item = value[key]
        if spec["type"] == "array":
            if (not isinstance(item, list) or len(item) > 40
                    or not all(isinstance(i, str) and 0 < len(i) <= 160 for i in item)
                    or len(set(item)) != len(item)):
                raise ReasoningFailure("invalid_citations")
        else:
            allowed = statuses if key == "status" and statuses is not None else spec.get("enum")
            if not isinstance(item, str) or len(item) > 1600 or (allowed is not None and item not in allowed):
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


def _references(value, context, *, require_applied_git=True):
    rows = {row["id"]: row for row in context["evidence"]}
    cited = set(value["evidence_ids"])
    changes = set(value["change_ids"])
    if not cited <= rows.keys() or not changes <= cited:
        raise ReasoningFailure("unknown_evidence")
    if require_applied_git:
        _check_current_changes(rows, changes, context["cutoff"])
    elif any(rows[item]["kind"] != "change" for item in changes):
        raise ReasoningFailure("invalid_change_reference")
    if not value["summary"].strip():
        raise ReasoningFailure("missing_summary")
    if value["status"] == "needs_evidence":
        if not value["missing_evidence"].strip() or changes:
            raise ReasoningFailure("missing_evidence_question")
    elif value["status"] == "no_incident":
        if changes or value["missing_evidence"].strip():
            raise ReasoningFailure("unsupported_no_incident")
    elif (require_applied_git and not changes) or value["missing_evidence"].strip():
        raise ReasoningFailure("unsupported_change")
    return rows


def _check_impact_citation(cited, context):
    if not any(row["kind"] == "impact" and all(row.get(k) == v for k, v in context["impact"].items())
               for row in cited):
        raise ReasoningFailure("missing_impact_citation")


def _check_finding_evidence(rows, value, context, *, allow_unknown_owner=False):
    cited = [rows[item] for item in value["evidence_ids"]]
    _check_impact_citation(cited, context)
    affected = {context["scope"]} | {rows[item].get("object_name") for item in value["change_ids"]}
    owners = {item["owner"] for item in context.get("directory", []) if item["service"] in affected}
    owner_supported = value["owner"] in owners or (allow_unknown_owner and not value["owner"])
    if not owner_supported or not value["alternative"].strip():
        raise ReasoningFailure("unsupported_owner_or_alternative")
    if not any(row["kind"] in {"metric", "log", "span"} for row in cited):
        raise ReasoningFailure("missing_symptom_evidence")


def _cohort_supported(value, rows):
    changes = [rows[ref] for ref in value["change_ids"]]
    if len(changes) != 1 or changes[0].get("source") not in {"k8s_audit", "feature_flag"}:
        return False
    cohorts = { (r.get("flag"), r.get("config")): r for ref in value["evidence_ids"]
                if (r := rows[ref]).get("name") == "ledger_rejections_by_treatment" }
    if set(cohorts) != {(f, c) for f in ("on", "off") for c in ("new", "old")}:
        return False
    by_flag = changes[0]["source"] == "feature_flag"
    target = changes[0].get("object_name", "")
    if not target or (not by_flag and changes[0].get("verb") != "patch"):
        return False
    for (flag, config), observation in cohorts.items():
        treated = flag == "on" if by_flag else config == "new"
        expected = "duplicate-key" if by_flag else "limit-exceeded"
        if (observation.get("flag_object" if by_flag else "config_object") != target or observation["eligible"] <= 0 or
                (treated and (observation["failed"] <= 0 or observation["rejection"] != expected)) or
                (not treated and observation["failed"] != 0)):
            return False
    return True


def _ground_direct_finding(value, rows, context):
    """Determine whether this observed failure supports these exact configuration fields."""
    impact = context["impact"]
    if (impact.get("coverage", 0) <= 0 or impact.get("eligible", 0) <= 0 or not impact.get("window_start") or
            Decimal(impact["failed"]) <= Decimal(impact["eligible"]) * (1 - Decimal(str(impact["objective"])))):
        raise ReasoningFailure("insufficient_current_impact")
    cited = [rows[ref] for ref in value["evidence_ids"] if rows[ref]["kind"] == "metric"]
    impact_start = datetime.fromisoformat(impact["window_start"])
    cutoff = datetime.fromisoformat(context["cutoff"])
    for key in value["change_ids"]:
        change = rows[key]
        if change["source"] != "git":
            # Independently covered matched controls must overlap the observed failing population.
            if any(not impact_start <= datetime.fromisoformat(metric["window_end"]) <= cutoff
                   for metric in cited if metric.get("name") == "ledger_rejections_by_treatment"):
                raise ReasoningFailure("insufficient_current_impact")
            continue
        if impact["coverage"] != 1:
            raise ReasoningFailure("insufficient_current_impact")
        field, target = change.get("field", ""), change.get("object_name")
        expected = None
        if field.endswith(".tcp.maxConnections"):
            expected = "envoy_cluster_upstream_cx_overflow"
        elif field.endswith((".http.http1MaxPendingRequests", ".http.http2MaxRequests")):
            expected = ("envoy_cluster_upstream_rq_pending_overflow" if "http1" in field
                        else "envoy_cluster_upstream_rq_active_overflow")
        elif field.endswith(".retries.attempts") and context.get("failed_recovery"):
            expected = "payment_retry_attempts"
        try:
            before, after = float(change["previous_value"]), float(change["current_value"])
            direction = after > before if expected == "payment_retry_attempts" else after < before
        except (KeyError, ValueError, TypeError):
            direction = False
        for metric in cited:
            labels = metric.get("labels", {})
            subject = (labels.get("destination_service") or service_of_cluster(labels.get("cluster")) or
                       labels.get("service"))
            caller = labels.get("source_workload") or labels.get("workload") or labels.get("service")
            observed = metric.get("impact_window_activity") if metric.get("basis") == "counter" else metric.get("value")
            start = max(datetime.fromisoformat(change["synced_at"]), impact_start)
            if (direction and expected and metric.get("name") == expected and subject == target
                    and caller == context["scope"] and type(observed) in (int, float) and observed > 0
                    and metric.get("at") and start <=
                    datetime.fromisoformat(metric["at"]) <= cutoff):
                break
        else:
            raise ReasoningFailure("unsupported_field_mechanism")


def validate_finding(value, context):
    """Validate either a role result or a human correction against the exact snapshot."""
    query = None
    if isinstance(value, dict) and "evidence_query" in value:
        value = dict(value)
        query = value.pop("evidence_query")
        if query is not None:
            if (value.get("status") != "needs_evidence" or not isinstance(query, dict) or
                    set(query) != {"name", "prediction_a", "prediction_b"} or query["name"] not in QUERIES or
                    not all(isinstance(query[k], str) and 0 < len(query[k].strip()) <= 360
                            for k in ("prediction_a", "prediction_b")) or
                    query["prediction_a"].strip() == query["prediction_b"].strip()):
                raise ReasoningFailure("invalid_evidence_query")
    _check_fields("investigator", value)
    index = {row["id"]: row for row in context["evidence"]}
    non_git = (value["status"] == "finding" and
               any(index.get(ref, {}).get("source") in {"k8s_audit", "feature_flag"} for ref in value["change_ids"]))
    rows = _references(value, context, require_applied_git=not non_git)
    if value["status"] == "finding":
        if non_git and not _cohort_supported(value, rows):
            raise ReasoningFailure("unsupported_change")
        _check_finding_evidence(rows, value, context, allow_unknown_owner=non_git and not context["directory"])
        if context.get("routing_stage"):
            _ground_direct_finding(value, rows, context)
    if value["status"] == "no_incident":
        impact = context["impact"]
        _check_impact_citation([rows[item] for item in value["evidence_ids"]], context)
        if (impact.get("coverage") != 1 or impact.get("eligible", 0) <= 0 or
                Decimal(impact["failed"]) > Decimal(impact["eligible"]) * (1 - Decimal(str(impact["objective"])))):
            raise ReasoningFailure("unsupported_no_incident")
    return {**value, **({"evidence_query": query} if query else {})}


def validate_rules_finding(value, context):
    """Ground a replay diagnosis or H1 correction without imposing a Git execution gate.
    An owner the directory does not establish is null, and is checked as no owner."""
    stated = value
    if isinstance(value, dict) and "owner" in value and value["owner"] is None:
        value = {**value, "owner": ""}
    _check_fields("investigator", value, statuses=("finding", "needs_evidence", "no_incident"))
    rows = _references(value, context, require_applied_git=False)
    if value["status"] == "finding":
        _check_finding_evidence(rows, value, context, allow_unknown_owner=True)
    elif value["status"] == "no_incident":
        _check_impact_citation([rows[item] for item in value["evidence_ids"]], context)
        if context["impact"]["coverage"] <= 0 or context["impact"]["eligible"] <= 0:
            raise ReasoningFailure("missing_measurement")
    return dict(stated)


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
