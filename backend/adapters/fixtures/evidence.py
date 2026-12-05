"""Build the bounded, point-in-time evidence shared by both incident roles."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from django.conf import settings

from adapters import presenters
from adapters.fixtures.part1 import parse_time
from config.container import container
from core.attribution.evidence import dataset_at, gather
from core.decision.time_base import establish_time_base
from core.domain.telemetry import TimeWindow
from core.slo.engine import evaluate
from core.slo.series import activity


TECHNICAL_VALUE = re.compile(r"[\w./:|+=%-]{1,192}", re.ASCII)
CHANGE_FIELDS = ("repository", "path", "object_kind", "object_name", "field", "previous_value",
                 "current_value", "commit_sha", "committed_at", "merged_at", "synced_at", "is_emergency")
SIGNAL_FIELDS = ("service", "source", "cluster", "reporter", "workload", "source_workload",
                 "destination_service", "response_code", "response_flags", "deployment", "upstream_cluster",
                 "http.route", "http.response.status_code", "server.address")
LOOKBACK = timedelta(days=7)
IMPACT_WINDOW = timedelta(minutes=5)
PER_KIND_LIMIT = 24
IMPACT_ID = "impact:eligible-payments"
OWNER_GAP = "owner not established"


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


def _cutoff(dataset, as_of):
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
    return cutoff


def _append_records(packet, records, kind, project, required=()):
    selected = {record.id for record in records[-PER_KIND_LIMIT:]}
    selected.update(required)
    included = [record for record in records if record.id in selected]
    if len(included) < len(records):
        packet["gaps"].append(f"{kind} results limited to {len(included)} of {len(records)} records.")
    packet["evidence"].extend({"id": record.id, "kind": kind, **project(record)} for record in included)


def build_packet(dataset_id: str, as_of: datetime | str | None = None, *, raw_only=False) -> dict:
    box = container()
    dataset = box.metrics.describe(dataset_id)
    cutoff = _cutoff(dataset, as_of)
    if dataset_id not in box.compact_fixtures.datasets():
        return _advanced_packet(box, dataset, cutoff, raw_only=raw_only)

    source = box.compact_fixtures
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
    packet = {
        "dataset_id": dataset_id, "cutoff": cutoff.isoformat(), "scope": policy.service, "impact": impact,
        "learning_policy": sha256(json.dumps(asdict(policy), sort_keys=True, default=str).encode()).hexdigest(),
        "directory": [{"service": item.id, "owner": item.owner} for item in source.services(dataset_id)],
        "evidence": [{"id": IMPACT_ID, "kind": "impact", "source": "request_observations", **impact}],
        "gaps": [],
    }
    if dataset_id == "corrected/scenario-A":
        configured = settings.CONTROLLED_VERIFICATION_MERCHANT
        if configured and not re.fullmatch(r"[\w.-]{1,64}", configured, re.ASCII):
            raise ValueError("CONTROLLED_VERIFICATION_MERCHANT must be a bounded merchant identifier.")
        packet["verification_target"] = {"scope": policy.service, "merchants": [configured] if configured else [],
                                         "source": "configured controlled workload"}
        if configured and (merchant_policy := _merchant_policy(policy.service, configured)) is not None:
            packet["verification_target"]["policies"] = {configured: merchant_policy}
        packet["probe_retry_storm"] = settings.CONTROLLED_PROBE_RETRY_STORM
    changes = source.changes(dataset_id, TimeWindow(cutoff - LOOKBACK, cutoff))
    if available < IMPACT_WINDOW:
        packet["gaps"].append("The five-minute impact window is only partially covered.")
    if cutoff < dataset.window.end:
        packet["gaps"].append("Full-window metric totals and undated compact evidence are unavailable at this cutoff.")
        changes = [change for change in changes if change.at is not None]
    _append_records(packet, changes, "change", lambda rec: {
        "source": rec.source,
        **_fields(rec.attributes, (*CHANGE_FIELDS, "action", "target", "applied_value", "time_known")),
    })
    _append_records(packet, source.all_series(dataset_id, window), "metric", lambda rec: {
        "name": rec.name, "labels": _fields(rec.labels, SIGNAL_FIELDS),
        "at": rec.points[-1][0].isoformat(), "value": rec.points[-1][1], "basis": rec.kind,
    })
    _append_records(packet, source.logs(dataset_id, window), "log", lambda rec: {
        "service": rec.service, "at": rec.timestamp.isoformat(), "trace_id": rec.trace_id,
        **_fields(rec.attributes, SIGNAL_FIELDS),
    })
    _append_records(packet, source.spans(dataset_id, window), "span", lambda rec: {
        "service": rec.service, "trace_id": rec.trace_id, "span_id": rec.span_id,
        "parent_span_id": rec.parent_span_id, "span_kind": rec.kind, "status": rec.status,
        "available_at": dataset.window.end.isoformat(), "timing": "undated compact span",
        **_fields(rec.attributes, SIGNAL_FIELDS),
    })
    return packet


def _series_impact(bundle, recent):
    # Time-series samples are cumulative. A delta needs an adjacent sample on both ends
    # and the whole interval must fit the five-minute impact window.
    cadence = next((item.points[1][0] - item.points[0][0] for item in bundle.series if len(item.points) >= 2), None)
    samples = {bucket.start: bucket for bucket in bundle.report.timeline}
    covered = []
    if cadence is not None:
        for at, bucket in samples.items():
            previous = at - cadence
            if previous >= recent.start and (previous in samples or previous == bundle.dataset.window.start):
                covered.append(bucket)
    return {
        "failed": sum(bucket.errors for bucket in covered),
        "eligible": sum(bucket.valid for bucket in covered),
        "excluded": 0,
        "coverage": len(covered) * cadence / IMPACT_WINDOW if covered else 0.0,
        "window_start": recent.start.isoformat(),
        "window_end": recent.end.isoformat(),
        "objective": float(bundle.report.objective),
        "basis": "series",
    }


def _merchant_policy(service, merchant):
    policies = settings.MERCHANT_SLO_POLICIES
    if not isinstance(policies, dict) or not isinstance(policies.get(service, {}), dict):
        raise ValueError("Merchant SLO policies must map services to merchant policy objects.")
    policy = policies.get(service, {}).get(merchant)
    if policy is not None and (
            not isinstance(policy, dict) or type(policy.get("min_eligible")) is not int or policy["min_eligible"] < 1
            or type(policy.get("objective")) not in (float, int) or not 0 < policy["objective"] <= 1
            or type(policy.get("min_coverage")) not in (float, int) or not 0 < policy["min_coverage"] <= 1):
        raise ValueError("Merchant SLO policy requires an objective, minimum eligible count and minimum coverage.")
    return policy


def _merchant_impacts(series, recent, service):
    """Measure matched outcomes for observed merchant IDs, independently from fleet counts."""
    streams = {}
    minute = timedelta(minutes=1)
    for record in series:
        merchant, outcome = record.labels.get("merchant"), record.labels.get("outcome")
        if (record.name != "payments_requests_total" or record.kind != "counter"
                or record.labels.get("service", "payments-api") != service
                or not isinstance(merchant, str) or not TECHNICAL_VALUE.fullmatch(merchant)
                or outcome not in {"success", "error"}):
            continue
        deltas = {}
        for (start, previous), (end, current) in zip(record.points, record.points[1:]):
            if (recent.start <= start < end <= recent.end and end - start == minute
                    and previous is not None and current is not None):
                deltas[end] = current if current < previous else current - previous
        streams.setdefault(merchant, {"success": [], "error": []})[outcome].append((record.id, deltas))

    impacts = []
    for merchant, sources in sorted(streams.items()):
        counters = sources["success"] + sources["error"]
        common = (set.intersection(*(set(deltas) for _, deltas in counters))
                  if sources["success"] and sources["error"] else set())
        valid = sum(sum(deltas[at] for at in common) for _, deltas in counters)
        failures = sum(sum(deltas[at] for at in common) for _, deltas in sources["error"])
        coverage = len(common) * minute / IMPACT_WINDOW
        policy = _merchant_policy(service, merchant)
        status = "policy-not-configured"
        if policy is not None:
            if coverage < policy["min_coverage"] or valid < policy["min_eligible"]:
                status = "insufficient-evidence"
            else:
                bad = Decimal(str(failures)) > Decimal(str(valid)) * (1 - Decimal(str(policy["objective"])))
                status = "breached" if bad else "within-objective"
        impacts.append({"merchant": merchant, "eligible": valid, "failed": failures,
                        "coverage": coverage, "policy": policy, "policy_status": status,
                        "window_start": recent.start.isoformat(), "window_end": recent.end.isoformat(),
                        "source_ids": [record_id for record_id, _ in counters]})
    return impacts


def _required_records(attribution):
    ids = {ref.id for ref in attribution.evidence}
    ids.update(ref.id for mechanism in attribution.mechanisms for ref in mechanism.evidence)
    ids.update(item.ref.id for item in attribution.untrusted_instructions)
    for group in (attribution.ruled_out, attribution.candidates, attribution.latent_risks, attribution.amplifiers):
        ids.update(item.change_id for item in group)
    ids.update(field.change_id for phase in attribution.earlier for field in phase.fields)
    if attribution.cause:
        ids.update(field.change_id for field in attribution.cause.fields)
    if attribution.prior_remediation:
        ids.add(attribution.prior_remediation.change_id)
    return ids


def _owner(directory, scope):
    """The directory owner of the failing scope, or None and the gap that says why."""
    if not directory:
        return None, f"{OWNER_GAP}: this telemetry source supplies no service directory for {scope}"
    entry = next((item for item in directory if item["service"] == scope), None)
    if entry is None:
        return None, f"{OWNER_GAP}: the service directory does not list {scope}"
    if not (entry["owner"] or "").strip():
        return None, f"{OWNER_GAP}: the service directory names no owner for {scope}"
    return entry["owner"], None


def _rules_finding(result, impact, owner):
    finding = result.attribution
    cause = finding.cause
    if finding.status == "ATTRIBUTED":
        status = "finding"
    elif finding.status in {"NO_FAILURE", "WITHIN_OBJECTIVE"} and impact["eligible"]:
        status = "no_incident"
    else:
        status = "needs_evidence"
    change_ids = [field.change_id for field in cause.fields] if status == "finding" and cause else []
    missing = ""
    if status == "needs_evidence":
        missing = finding.question or next(iter(finding.gaps), "More covered observations are needed at this cutoff.")
    summary = cause.summary if cause else " ".join(result.severity.reasons)
    if status == "needs_evidence" and not result.report.valid and not finding.evidence:
        summary = "No usable availability measurement is available at this cutoff."
    return {
        "status": status,
        "summary": summary,
        "owner": owner,     # None when the directory does not establish one; the packet states the gap
        "evidence_ids": list(dict.fromkeys([IMPACT_ID, *(ref.id for ref in finding.evidence), *change_ids])),
        "change_ids": list(dict.fromkeys(change_ids)),
        "alternative": next((item.reason for item in finding.ruled_out), ""),
        "missing_evidence": missing,
    }


def _advanced_packet(box, dataset, cutoff, *, raw_only=False):
    policy = box.slo_policy()
    policy = replace(policy, timeline_span=max(policy.timeline_span, IMPACT_WINDOW * 2))
    if raw_only:
        establish_time_base(box.decision_clock(cutoff, dataset.dataset_id).now(), dataset_at(dataset, cutoff),
                            box.ports.max_clock_skew)
        bundle = gather(box.metrics, box.logs, box.traces, box.changes, box.decision_policy(dataset.dataset_id, policy),
                        dataset.dataset_id, box.mechanisms().settings, as_of=cutoff)
        result = None
    else:
        bundle, result = box.diagnosis_snapshot(dataset.dataset_id, policy=policy, as_of=cutoff)
    recent = TimeWindow(max(dataset.window.start, cutoff - IMPACT_WINDOW), cutoff)
    impact = _series_impact(bundle, recent)
    directory = [{"service": item.id, "owner": item.owner} for item in box.metrics.services(dataset.dataset_id)]
    owner, owner_gap = _owner(directory, bundle.report.service)
    packet = {
        "mode": "hosted" if raw_only else "rules", "dataset_id": dataset.dataset_id, "cutoff": cutoff.isoformat(),
        "scope": bundle.report.service, "impact": impact, "directory": directory,
        "evidence": [{"id": IMPACT_ID, "kind": "impact", "source": "counter_series", **impact}],
        "gaps": [] if raw_only else list(result.attribution.gaps),
    }
    if not raw_only:
        packet["diagnosis"] = presenters.diagnosis(result, proposal=None)
        packet["rules_finding"] = _rules_finding(result, impact, owner)
    if dataset.dataset_id.startswith(("advanced/", "variants/")):
        packet["learning_policy"] = sha256(json.dumps(asdict(policy), sort_keys=True, default=str).encode()).hexdigest()
        protocol = bundle.environment.get("protocol")
        if isinstance(protocol, str) and TECHNICAL_VALUE.fullmatch(protocol):
            packet["protocol"] = protocol
    if impact["coverage"] < 1:
        packet["gaps"].append("Adjacent counter samples cover only part of the five-minute impact window.")
    if owner_gap:
        packet["gaps"].append(owner_gap)
    required = ({item.id for item in bundle.changes} if raw_only else _required_records(result.attribution))
    cohorts = _merchant_impacts(bundle.series, recent, packet["scope"])
    if cohorts:
        packet["merchant_impact"] = cohorts
        required.update(record_id for cohort in cohorts for record_id in cohort["source_ids"])

    def metric(record):
        at, value = record.points[-1]
        signal = activity(record, bundle.signal_start, cutoff)
        recent_signal = activity(record, recent.start, cutoff)
        return {
            "name": record.name, "labels": _fields(record.labels, (*SIGNAL_FIELDS, "route", "le", "pod", "merchant", "outcome")),
            "at": at.isoformat(), "value": value, "basis": record.kind,
            "window_start": bundle.signal_start.isoformat(), "window_end": cutoff.isoformat(),
            "window_activity": signal.total if signal.has_history else None,
            "impact_window_activity": recent_signal.total if recent_signal.has_history else None,
            "missing_samples": signal.no_data_steps,
        }

    def span(record):
        available = (record.start + timedelta(milliseconds=record.duration_ms)
                     if record.start is not None and record.duration_ms is not None else dataset.window.end)
        return {
            "service": record.service, "trace_id": record.trace_id, "span_id": record.span_id,
            "parent_span_id": record.parent_span_id, "span_kind": record.kind, "status": record.status,
            "start": record.start.isoformat() if record.start else None, "duration_ms": record.duration_ms,
            "available_at": available.isoformat(), **_fields(record.attributes, SIGNAL_FIELDS),
        }

    _append_records(packet, tuple(item for item in bundle.series if item.points), "metric", metric, required)
    _append_records(packet, bundle.logs, "log", lambda rec: {
        "service": rec.service, "at": rec.timestamp.isoformat(), "trace_id": rec.trace_id,
        "level": rec.level, "message_excerpt": rec.message[:320], **_fields(rec.attributes, SIGNAL_FIELDS),
    }, required)
    _append_records(packet, bundle.spans, "span", span, required)
    _append_records(packet, bundle.changes, "change", lambda rec: {
        "source": rec.source, "at": rec.at.isoformat() if rec.at else None,
        **_fields(rec.attributes, (*CHANGE_FIELDS, "action", "target", "applied_value", "applied_revision",
                                  "verb", "actor", "author", "merged_by", "resource", "flag", "time_known")),
    }, required)
    return packet
