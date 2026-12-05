"""Project only the incident's allowed evidence, invoke the role and validate its result."""
import json
import re

from core.domain.actions import ReasoningRequest
from core.ports.reasoning import Reasoning

from .contracts import ReasoningFailure, SCHEMAS, validate_finding, validate_plan
from .openai import OpenAIReasoning


# Input comes from the fixture/live adapter, never a browser-supplied evidence list.
# Keep raw log messages, human names, request payloads and commit text out of hosted requests.
RECORD_FIELDS = {
    "impact": {"failed", "eligible", "excluded", "coverage", "window_start", "window_end", "objective", "source", "scope", "basis"},
    "metric": {"name", "metric", "value", "unit", "at", "timestamp", "window_start", "window_end",
               "labels", "basis", "reporter", "service", "response_flags", "source", "eligible", "failed",
               "flag", "config", "rejection", "available_at", "flag_object", "config_object", "window_activity",
               "impact_window_activity"},
    "log": {"timestamp", "at", "service", "trace_id", "reporter", "response_flags",
            "upstream_cluster", "level", "response_code", "status_code", "request_id"},
    "span": {"service", "trace_id", "span_id", "parent_span_id", "span_kind", "status", "status_code",
             "http_status", "start", "duration_ms", "attributes", "available_at", "timing",
             "http.route", "http.response.status_code", "server.address"},
    "change": {"source", "object_name", "object_kind", "field", "repository", "path", "commit_sha",
               "previous_value", "current_value", "committed_at", "merged_at", "synced_at", "is_emergency",
               "at", "verb"},
}
ATTRIBUTE_FIELDS = {
    "service", "source", "reporter", "destination_service", "source_service", "response_code",
    "response_flags", "deployment", "cluster", "status", "upstream_cluster", "workload", "source_workload",
    "http.route", "http.response.status_code", "http.status_code", "peer.service", "route",
    "scope", "scope_kind", "merchant", "outcome",
}
SECRET = re.compile(r"(?i)\b(?:sk-[a-z0-9_-]{12,}|bearer\s+[^\s,]+|[\w.+-]+@[\w.-]+\.[a-z]{2,})")


def _project(fields, source):
    result = {}
    for key in fields:
        if key not in source:
            continue
        item = source[key]
        if isinstance(item, str):
            result[key] = SECRET.sub("[redacted]", item)[:1600]
        elif item is None or type(item) in {int, float, bool}:
            result[key] = item
        elif key in {"labels", "attributes"} and isinstance(item, dict):
            result[key] = _project(ATTRIBUTE_FIELDS, item)
    return result


def _public_context(task, context):
    records = []
    by_kind = {}
    required = set((context.get("reviewed_finding") or {}).get("evidence_ids", []))
    required.update(context.get("fallback_context", {}).get("measurement", {}).get("evidence_ids", []))
    limit = 12 if context.get("routing_stage") == "luna" else 24
    for row in context["evidence"]:
        kind = row.get("kind")
        if kind in RECORD_FIELDS:
            if context.get("routing_stage") and kind != "impact" and row["id"] not in required:
                by_kind[kind] = by_kind.get(kind, 0) + 1
                if by_kind[kind] > limit:
                    continue
            records.append(_project(RECORD_FIELDS[kind] | {"id", "kind"}, row))
    packet = {
        **_project({"scope", "cutoff"}, context),
        "impact": _project(RECORD_FIELDS["impact"], context["impact"]),
        "gaps": [SECRET.sub("[redacted]", gap)[:240] for gap in context.get("gaps", [])[:16]
                 if isinstance(gap, str)],
        "directory": [_project({"service", "owner"}, row) for row in context.get("directory", [])],
        "evidence": records,
    }
    if context.get("routing_stage"):
        packet["routing_stage"] = context["routing_stage"]
        if len(records) < len(context["evidence"]):
            packet["gaps"].append("Only the bounded role selection of the pinned evidence is shown.")
    if context.get("investigation_scope"):
        packet["investigation_scope"] = _project({"service", "kind", "merchant"}, context["investigation_scope"])
    if context.get("merchant_impact"):
        packet["merchant_impact"] = [
            _project({"merchant", "eligible", "failed", "coverage", "policy_status", "window_start", "window_end"}, item)
            for item in context["merchant_impact"][:24]
        ]
    if context.get("fallback_context"):
        previous = context["fallback_context"]
        packet["prior_attempt"] = _project({"reason", "summary", "question", "alternative"}, previous)
        packet["measurement"] = {
            **_project({"query", "status", "cutoff", "source", "prediction_a", "prediction_b"}, previous.get("measurement", {})),
            "evidence_ids": previous.get("measurement", {}).get("evidence_ids", []),
        }
    if context.get("failed_recovery"):
        packet["failed_recovery"] = _project(
            {"effect_id", "action_digest", "applied_revision", "verification_status", "cutoff"},
            context["failed_recovery"],
        )
        packet["failed_recovery"]["failed_scopes"] = [
            SECRET.sub("[redacted]", item)[:120] for item in context["failed_recovery"].get("failed_scopes", [])
            if isinstance(item, str)
        ][:24]
    if context.get("verification_target"):
        target = context["verification_target"]
        packet["verification_target"] = {
            **_project({"scope", "source"}, target),
            "merchants": [SECRET.sub("[redacted]", item)[:120] for item in target.get("merchants", [])
                          if isinstance(item, str)][:24],
        }
    if task == "planner":
        finding = context.get("reviewed_finding") or {}
        revision = context.get("finding_revision")
        if type(revision) is not int or revision < 1 or finding.get("status") != "finding":
            raise ReasoningFailure("review_required")
        approved = {key: finding.get(key) for key in SCHEMAS["investigator"]["properties"]}
        validate_finding(approved, context)
        packet["finding_revision"] = revision
        if context.get("admission"):
            packet["admission"] = _project({"source", "stage", "finding_revision", "evidence_digest"},
                                           context["admission"])
        packet["reviewed_finding"] = {
            **_project({"status", "summary", "owner", "alternative"}, approved),
            "evidence_ids": approved["evidence_ids"], "change_ids": approved["change_ids"],
        }
    def size():
        return len(json.dumps(packet, ensure_ascii=False, allow_nan=False).encode("utf-8"))

    # Procedure IDs are namespaced and never join the citable incident evidence.
    lessons = []
    for row in context.get("guidance", {}).get("lessons", [])[:3]:
        lesson = _project({"lesson_version_id", "version", "kind", "suggested_check",
                           "applies_when", "exclude_when"}, row)
        for key in ("applies_when", "exclude_when"):
            values = row.get(key)
            if isinstance(values, list):
                lesson[key] = [SECRET.sub("[redacted]", v)[:200] for v in values if isinstance(v, str)][:8]
        if lesson.get("suggested_check") and lesson.get("lesson_version_id"):
            lessons.append(lesson)
    if lessons:
        packet["guidance"] = lessons
        while lessons and size() > 32768:
            lessons.pop()
        if not lessons:
            del packet["guidance"]
    if context.get("routing_stage") and size() > 32768:
        if not any("bounded role selection" in gap for gap in packet["gaps"]):
            packet["gaps"].append("Only the bounded role selection of the pinned evidence is shown.")
        # Preserve the admission and discriminator references plus measured impact.
        # Drop optional records from the tail of each kind so one long stream cannot crowd out others.
        removable = {}
        for row in records:
            if row["kind"] != "impact" and row["id"] not in required:
                removable.setdefault(row["kind"], []).append(row)
        while removable and size() > 32768:
            kind = max(removable, key=lambda key: len(removable[key]))
            records.remove(removable[kind].pop())
            if not removable[kind]:
                del removable[kind]
    if size() > 32768:
        raise ReasoningFailure("evidence_budget_exceeded")
    return packet


def propose(task: str, context: dict, provider: Reasoning[ReasoningRequest] | None = None) -> dict:
    if task not in SCHEMAS:
        raise ReasoningFailure("unknown_role")
    packet = _public_context(task, context)
    provider = provider if provider is not None else OpenAIReasoning()
    output = provider.propose(ReasoningRequest(task, packet))
    metadata = {"adapter": output.adapter, "model": output.model, "response_id": output.response_id,
                "request_id": output.request_id, "input_tokens": output.input_tokens,
                "output_tokens": output.output_tokens, "tokens_used": output.tokens_used,
                "usage_status": output.usage_status, "cached_input_tokens": output.cached_input_tokens}
    if output.requested_service_tier is not None:
        metadata["requested_service_tier"] = output.requested_service_tier
    if output.service_tier is not None:
        metadata["service_tier"] = output.service_tier
    if output.retry_after_seconds is not None:
        metadata["retry_after_seconds"] = output.retry_after_seconds
    if not output.available:
        raise ReasoningFailure(output.failure or "provider_unavailable", metadata)
    try:
        value = json.loads(output.raw)
    except (ValueError, TypeError):
        raise ReasoningFailure("invalid_json", metadata) from None
    try:
        validator = validate_finding if task == "investigator" else validate_plan
        # First reject unseen citations, then check currency against the authoritative full snapshot.
        validator(value, packet)
        validated = validator(value, context)
    except ReasoningFailure as error:
        raise ReasoningFailure(error.code, metadata) from None
    return {**validated, "provider": metadata}
