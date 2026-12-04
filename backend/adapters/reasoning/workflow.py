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
    "impact": {"failed", "eligible", "excluded", "coverage", "window_start", "window_end", "objective", "source"},
    "metric": {"name", "metric", "value", "unit", "at", "timestamp", "window_start", "window_end",
               "labels", "basis", "reporter", "service", "response_flags"},
    "log": {"timestamp", "at", "service", "trace_id", "reporter", "response_flags",
            "upstream_cluster", "level", "response_code", "status_code", "request_id"},
    "span": {"service", "trace_id", "span_id", "parent_span_id", "span_kind", "status", "status_code",
             "http_status", "start", "duration_ms", "attributes", "available_at", "timing",
             "http.route", "http.response.status_code", "server.address"},
    "change": {"source", "object_name", "object_kind", "field", "repository", "path", "commit_sha",
               "previous_value", "current_value", "committed_at", "merged_at", "synced_at", "is_emergency"},
}
ATTRIBUTE_FIELDS = {
    "service", "source", "reporter", "destination_service", "source_service", "response_code",
    "response_flags", "deployment", "cluster", "status", "upstream_cluster", "workload", "source_workload",
    "http.route", "http.response.status_code", "http.status_code", "peer.service", "route",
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
    for row in context["evidence"]:
        kind = row.get("kind")
        if kind in RECORD_FIELDS:
            records.append(_project(RECORD_FIELDS[kind] | {"id", "kind"}, row))
    packet = {
        **_project({"scope", "cutoff"}, context),
        "impact": _project(RECORD_FIELDS["impact"], context["impact"]),
        "gaps": [SECRET.sub("[redacted]", gap)[:240] for gap in context.get("gaps", [])[:16]
                 if isinstance(gap, str)],
        "directory": [_project({"service", "owner"}, row) for row in context.get("directory", [])],
        "evidence": records,
    }
    if task == "planner":
        finding = context.get("reviewed_finding") or {}
        revision = context.get("finding_revision")
        if type(revision) is not int or revision < 1 or finding.get("status") != "finding":
            raise ReasoningFailure("review_required")
        approved = {key: finding.get(key) for key in SCHEMAS["investigator"]["properties"]}
        validate_finding(approved, context)
        packet["finding_revision"] = revision
        packet["reviewed_finding"] = {
            **_project({"status", "summary", "owner", "alternative"}, approved),
            "evidence_ids": approved["evidence_ids"], "change_ids": approved["change_ids"],
        }
    if len(json.dumps(packet, ensure_ascii=False, allow_nan=False).encode("utf-8")) > 32768:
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
                "output_tokens": output.output_tokens, "tokens_used": output.tokens_used}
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
        validated = validate_finding(value, packet) if task == "investigator" else validate_plan(value, packet)
    except ReasoningFailure as error:
        raise ReasoningFailure(error.code, metadata) from None
    return {**validated, "provider": metadata}
