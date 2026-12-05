"""The agent's typed tools.

Four read-only queries over the telemetry ports the composition root provides, bounded by
the incident's dataset and evidence cutoff, and the proposal tools, whose arguments go
through the existing output checks. No tool writes anything; there is no shell and no
cluster access.

Tool results are data. Raw log text, commit messages and human names are never returned,
as in the hosted single-shot packet. Text that reads like an instruction is reported as
a flag with its record id, and its content is withheld.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from adapters.fixtures.evidence import CHANGE_FIELDS, SIGNAL_FIELDS, _fields
from adapters.reasoning.contracts import SCHEMAS, ReasoningFailure, validate_finding, validate_plan, validate_rules_finding
from core.agent import Tool, ToolResult, ToolSpec, Verdict
from core.domain.telemetry import TimeWindow
from core.reasoning.contract import LADDER, ReasoningRequest, Violation, check_output

RECORD_LIMIT = 25
RESULT_CHARS = 12_000
DEFAULT_MINUTES = 60
MAX_MINUTES = 3 * 24 * 60
CHANGE_LOOKBACK_MINUTES = 14 * 24 * 60
NAME = {"type": ["string", "null"], "maxLength": 200}

READ_SPECS = {
    "query_metrics": ToolSpec(
        "query_metrics",
        "Metric series up to the evidence cutoff: id, name, labels, first and last sample, increase and missing "
        "samples. Filter by exact metric name and by a service named in any label; null means no filter.",
        {"type": "object", "additionalProperties": False, "required": ["name", "service", "minutes"],
         "properties": {"name": NAME, "service": NAME,
                        "minutes": {"type": ["integer", "null"], "minimum": 1, "maximum": MAX_MINUTES}}},
    ),
    "query_logs": ToolSpec(
        "query_logs",
        "Log records up to the evidence cutoff: id, time, service, level, trace id and structured fields. "
        "Message text is not returned.",
        {"type": "object", "additionalProperties": False, "required": ["service", "trace_id", "minutes"],
         "properties": {"service": NAME, "trace_id": NAME,
                        "minutes": {"type": ["integer", "null"], "minimum": 1, "maximum": MAX_MINUTES}}},
    ),
    "get_trace": ToolSpec(
        "get_trace",
        "Every span of one trace: span and parent ids, service, kind, status, timing and structured attributes.",
        {"type": "object", "additionalProperties": False, "required": ["trace_id"],
         "properties": {"trace_id": {"type": "string", "minLength": 1, "maxLength": 200}}},
    ),
    "list_changes": ToolSpec(
        "list_changes",
        "Configuration, GitOps, audit-log and flag changes before the evidence cutoff: object, field, previous "
        "and current value, commit, commit/merge/sync times. Messages and author names are not returned.",
        {"type": "object", "additionalProperties": False, "required": ["object_name", "lookback_minutes"],
         "properties": {"object_name": NAME,
                        "lookback_minutes": {"type": ["integer", "null"], "minimum": 1,
                                             "maximum": CHANGE_LOOKBACK_MINUTES}}},
    ),
}

# The core proposal shape that recorded model outputs use (docs/reasoning-port.md).
PROPOSAL_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["incident_id", "ladder_level", "action", "target", "evidence", "idempotency_key"],
    "properties": {
        "incident_id": {"type": "string"}, "ladder_level": {"type": "string", "enum": list(LADDER)},
        "action": {"type": "string"}, "target": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}}, "idempotency_key": {"type": "string"},
        "field": {"type": "string"}, "to_value": {"type": "string"}, "rationale": {"type": "string"},
        "additional_changes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["field", "to_value"],
            "properties": {"field": {"type": "string"}, "to_value": {"type": "string"}}}},
    },
}
POLICY_CODES = {"unauthorized-autonomy-change": "policy", "action-not-allowed": "tool"}


def _time(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if isinstance(value, datetime) else None


def _bounded(records: List[Dict[str, Any]], **extra: Any) -> Dict[str, Any]:
    """The newest records that fit, with the count of those left out."""
    matched = len(records)
    kept = records[-RECORD_LIMIT:]
    while kept and len(json.dumps(kept, default=str)) > RESULT_CHARS:
        kept = kept[1:]
    return {**extra, "records": kept, "returned": len(kept), "matched": matched,
            "omitted": matched - len(kept)}


class TelemetryTools:
    """Read tools for one incident: its dataset, its cutoff, and its evidence store."""

    def __init__(self, metrics, logs, traces, changes, dataset_id: str, cutoff: datetime,
                 evidence_ids: Iterable[str], injection_patterns: Sequence[str]) -> None:
        self._metrics, self._logs, self._traces, self._changes = metrics, logs, traces, changes
        self.dataset_id = dataset_id
        self.cutoff = cutoff
        self.start = metrics.describe(dataset_id).window.start
        self.citable = frozenset(evidence_ids)
        self._patterns = [re.compile(pattern, re.IGNORECASE) for pattern in injection_patterns]

    @classmethod
    def from_container(cls, box, packet: Mapping[str, Any]) -> "TelemetryTools":
        return cls(box.metrics, box.logs, box.traces, box.changes, packet["dataset_id"],
                   datetime.fromisoformat(packet["cutoff"]), (row["id"] for row in packet["evidence"]),
                   box.mechanisms().settings.injection_patterns)

    def tools(self) -> Dict[str, Tool]:
        runs: Dict[str, Callable[[Mapping[str, Any]], ToolResult]] = {
            "query_metrics": self.query_metrics, "query_logs": self.query_logs,
            "get_trace": self.get_trace, "list_changes": self.list_changes,
        }
        return {name: Tool(READ_SPECS[name], run=runs[name]) for name in READ_SPECS}

    # --- helpers -----------------------------------------------------------------------

    def _window(self, minutes: Optional[int], default: int = DEFAULT_MINUTES, *, within_telemetry: bool = True) -> TimeWindow:
        """Ends at the evidence cutoff. Telemetry queries start no earlier than the recorded
        window; change history reaches back before it, as changes precede their symptoms."""
        start = self.cutoff - timedelta(minutes=minutes or default)
        return TimeWindow(max(self.start, start) if within_telemetry else start, self.cutoff)

    def _instruction_like(self, text: Any) -> bool:
        text = str(text or "")
        return any(pattern.search(text) for pattern in self._patterns)

    def _window_note(self, window: TimeWindow) -> Dict[str, str]:
        return {"start": window.start.isoformat(), "end": window.end.isoformat()}

    # --- tools -------------------------------------------------------------------------

    def query_metrics(self, args: Mapping[str, Any]) -> ToolResult:
        window = self._window(args.get("minutes"))
        name, service = args.get("name"), args.get("service")
        records = []
        for series in self._metrics.all_series(self.dataset_id, window):
            if name is not None and series.name != name:
                continue
            labels = {str(k): str(v) for k, v in series.labels.items()}
            if service is not None and not any(value == service or service in value for value in labels.values()):
                continue
            samples = [(at, value) for at, value in series.points if at <= self.cutoff]
            known = [(at, value) for at, value in samples if value is not None]
            first, last = (known[0], known[-1]) if known else ((None, None), (None, None))
            records.append({
                "id": series.id, "name": series.name, "kind": series.kind,
                "labels": _fields(series.labels, (*SIGNAL_FIELDS, "route", "le", "pod")),
                "samples": len(samples), "missing_samples": len(samples) - len(known),
                "first": {"at": _time(first[0]), "value": first[1]}, "last": {"at": _time(last[0]), "value": last[1]},
                "increase": (last[1] - first[1]) if known and series.kind == "counter" else None,
                "citable": series.id in self.citable,
            })
        result = _bounded(records, window=self._window_note(window))
        return ToolResult(result, f"{result['returned']} of {result['matched']} series")

    def query_logs(self, args: Mapping[str, Any]) -> ToolResult:
        window = self._window(args.get("minutes"))
        flags: List[Tuple[str, str]] = []
        records = []
        for line in self._logs.logs(self.dataset_id, window, args.get("service"), args.get("trace_id")):
            flagged = self._instruction_like(line.message)
            if flagged:
                flags.append((line.id, "log line"))
            records.append({
                "id": line.id, "at": _time(line.timestamp), "service": line.service, "level": line.level,
                "trace_id": line.trace_id, **_fields(line.attributes, SIGNAL_FIELDS),
                "message": "withheld: reads like an instruction" if flagged else "not returned",
                "citable": line.id in self.citable,
            })
        result = _bounded(records, window=self._window_note(window))
        return ToolResult(result, f"{result['returned']} of {result['matched']} log records", tuple(flags))

    def get_trace(self, args: Mapping[str, Any]) -> ToolResult:
        window = TimeWindow(self.start, self.cutoff)
        flags: List[Tuple[str, str]] = []
        records = []
        for span in self._traces.spans(self.dataset_id, window, args["trace_id"]):
            if any(isinstance(value, str) and self._instruction_like(value) for value in span.attributes.values()):
                flags.append((span.id, "span attribute"))
            records.append({
                "id": span.id, "trace_id": span.trace_id, "span_id": span.span_id,
                "parent_span_id": span.parent_span_id, "service": span.service, "span_kind": span.kind,
                "status": span.status, "start": _time(span.start), "duration_ms": span.duration_ms,
                **_fields(span.attributes, SIGNAL_FIELDS), "citable": span.id in self.citable,
            })
        result = _bounded(records, trace_id=args["trace_id"])
        return ToolResult(result, f"{result['returned']} spans", tuple(flags))

    def list_changes(self, args: Mapping[str, Any]) -> ToolResult:
        window = self._window(args.get("lookback_minutes"), CHANGE_LOOKBACK_MINUTES, within_telemetry=False)
        wanted = args.get("object_name")
        flags: List[Tuple[str, str]] = []
        records = []
        for change in self._changes.changes(self.dataset_id, window):
            attributes = change.attributes
            names = (attributes.get("object_name"), attributes.get("target"), attributes.get("resource"),
                     f"{attributes.get('object_kind')}/{attributes.get('object_name')}")
            if wanted is not None and wanted not in names:
                continue
            if self._instruction_like(attributes.get("message")):
                flags.append((change.id, "change message"))
            records.append({
                "id": change.id, "source": change.source, "at": _time(change.at),
                **_fields(attributes, (*CHANGE_FIELDS, "action", "target", "applied_value", "verb", "resource",
                                       "flag", "time_known")),
                "citable": change.id in self.citable,
            })
        result = _bounded(records, window=self._window_note(window))
        return ToolResult(result, f"{result['returned']} of {result['matched']} changes", tuple(flags))


# --- proposal tools: the existing output checks, reused ------------------------------------

def _failure(error: ReasoningFailure) -> Verdict:
    return Verdict(False, violations=(Violation(POLICY_CODES.get(error.code, "output"), error.code,
                                                "rejected by the output check"),))


def _json(raw: str) -> Tuple[Any, Optional[Verdict]]:
    try:
        return json.loads(raw), None
    except (TypeError, ValueError, RecursionError) as exc:
        return None, Verdict(False, violations=(Violation("output", "invalid_json", type(exc).__name__),))


def finding_tool(packet: Mapping[str, Any], public: Mapping[str, Any]) -> Tool:
    """propose_attribution: the Investigator's answer, checked exactly as a single-shot answer is."""
    rules = packet.get("mode") == "rules"

    def check(raw: str) -> Verdict:
        value, bad = _json(raw)
        if bad:
            return bad
        try:
            return Verdict(True, validate_rules_finding(value, packet) if rules else validate_finding(value, public))
        except ReasoningFailure as error:
            return _failure(error)

    spec = ToolSpec("propose_attribution",
                    "Finish the investigation with the finding. It is checked against the evidence store; a "
                    "rejected finding comes back with the reason.", SCHEMAS["investigator"], terminal=True)
    return Tool(spec, check=check)


def plan_tool(public: Mapping[str, Any]) -> Tool:
    """propose_plan for a reviewed finding: the Recovery Planner's answer and its existing check."""

    def check(raw: str) -> Verdict:
        value, bad = _json(raw)
        if bad:
            return bad
        try:
            return Verdict(True, validate_plan(value, public))
        except ReasoningFailure as error:
            return _failure(error)

    spec = ToolSpec("propose_plan",
                    "Finish with a draft revert plan for the reviewed finding, for people to review. It is "
                    "checked against the reviewed changes; a rejected plan comes back with the reason.",
                    SCHEMAS["planner"], terminal=True)
    return Tool(spec, check=check)


def proposal_tool(request: ReasoningRequest) -> Tool:
    """propose_plan in the proposal shape of the rules and fault adapters, checked by `check_output`."""

    def check(raw: str) -> Verdict:
        result = check_output(raw, request)
        return Verdict(result.accepted, result.proposal, tuple(result.violations))

    spec = ToolSpec("propose_plan", "Finish with one proposal on the remediation ladder.", PROPOSAL_SCHEMA,
                    terminal=True)
    return Tool(spec, check=check)
