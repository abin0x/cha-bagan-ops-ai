"""Build the bounded, point-in-time evidence shared by both incident roles."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from adapters.fixtures.part1 import parse_time
from config.container import container
from core.decision.time_base import establish_time_base
from core.domain.telemetry import TimeWindow
from core.slo.engine import evaluate


TECHNICAL_VALUE = re.compile(r"[\w./:|+=%-]{1,192}", re.ASCII)
CHANGE_FIELDS = ("repository", "path", "object_kind", "object_name", "field", "previous_value",
                 "current_value", "commit_sha", "committed_at", "merged_at", "synced_at", "is_emergency")
SIGNAL_FIELDS = ("service", "source", "cluster", "reporter", "workload", "source_workload",
                 "destination_service", "response_code", "response_flags", "deployment", "upstream_cluster",
                 "http.route", "http.response.status_code", "server.address")
LOOKBACK = timedelta(days=7)
IMPACT_WINDOW = timedelta(minutes=5)
PER_KIND_LIMIT = 24


def _fields(raw, allowed):
    """Only transmit structured signal fields. Raw log text and Git messages stay local."""
    result = {}
    for key in allowed:
        value = raw.get(key)
        if isinstance(value, datetime):
            result[key] = value.isoformat()
        elif isinstance(value, (int, float, bool)) or (isinstance(value, str) and TECHNICAL_VALUE.fullmatch(value)):
            result[key] = value
    return result


def build_packet(dataset_id: str, as_of: datetime | str | None = None) -> dict:
    box = container()
    # The hosted packet derives impact from compact per-request observations.
    source = box.compact_fixtures
    dataset = source.describe(dataset_id)
    if as_of is None:
        cutoff = dataset.decision_time
    elif isinstance(as_of, str):
        cutoff = parse_time(as_of)
    else:
        cutoff = as_of
    if not isinstance(cutoff, datetime) or cutoff.utcoffset() is None:
        raise ValueError("as_of must be an offset-aware timestamp")
    if not dataset.window.start <= cutoff <= dataset.decision_time:
        raise ValueError("as_of must lie inside the telemetry window")
    establish_time_base(box.decision_clock(cutoff).now(), dataset, box.ports.max_clock_skew)

    window = TimeWindow(dataset.window.start, cutoff)
    recent = TimeWindow(max(window.start, cutoff - IMPACT_WINDOW), cutoff)
    policy = box.slo_policy()
    rows = [row for row in source.requests(dataset_id, recent) if row.service == policy.service]
    report = evaluate(rows, policy, dataset, as_of=cutoff)
    available = max(timedelta(0), min(cutoff, dataset.window.end) - recent.start)
    impact = {
        "failed": report.errors, "eligible": report.valid, "excluded": report.excluded,
        "coverage": available / IMPACT_WINDOW, "window_start": recent.start.isoformat(),
        "window_end": cutoff.isoformat(), "objective": float(policy.objective),
    }
    evidence = [{"id": "impact:eligible-payments", "kind": "impact", "source": "request_observations", **impact}]
    gaps = []
    if available < IMPACT_WINDOW:
        gaps.append("The five-minute impact window is only partially covered.")
    if cutoff < dataset.window.end:
        gaps.append("Full-window metric totals and undated compact spans are unavailable at this cutoff.")

    def emit(records, kind, project):
        if len(records) > PER_KIND_LIMIT:
            gaps.append(f"{kind} results limited to the last {PER_KIND_LIMIT} of {len(records)} records.")
        for record in records[-PER_KIND_LIMIT:]:
            evidence.append({"id": record.id, "kind": kind, **project(record)})

    changes = source.changes(dataset_id, TimeWindow(cutoff - LOOKBACK, cutoff))
    emit(changes, "change", lambda rec: {
        "source": rec.source, **_fields(rec.attributes, (*CHANGE_FIELDS, "action", "target", "applied_value")),
    })
    emit(source.all_series(dataset_id, window), "metric", lambda rec: {
        "name": rec.name, "labels": _fields(rec.labels, SIGNAL_FIELDS),
        "at": rec.points[-1][0].isoformat(), "value": rec.points[-1][1], "basis": rec.kind,
    })
    emit(source.logs(dataset_id, window), "log", lambda rec: {
        "service": rec.service, "at": rec.timestamp.isoformat(), "trace_id": rec.trace_id,
        **_fields(rec.attributes, SIGNAL_FIELDS),
    })
    emit(source.spans(dataset_id, window), "span", lambda rec: {
        "service": rec.service, "trace_id": rec.trace_id, "span_id": rec.span_id,
        "parent_span_id": rec.parent_span_id, "span_kind": rec.kind, "status": rec.status,
        "available_at": dataset.window.end.isoformat(), "timing": "undated compact span",
        **_fields(rec.attributes, SIGNAL_FIELDS),
    })
    return {
        "dataset_id": dataset_id, "cutoff": cutoff.isoformat(), "scope": policy.service, "impact": impact,
        "directory": [{"service": item.id, "owner": item.owner} for item in source.services(dataset_id)],
        "evidence": evidence, "gaps": gaps,
    }
