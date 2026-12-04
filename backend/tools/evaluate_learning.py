"""Evaluate published development labels separately from incident decision code."""
import json
import os

import django


# Development labels based on the public acceptance cases and fixture generator.
LABELS = {
    "advanced/scenario-I": {
        "status": "finding", "entity": "DestinationRule/ledger-service", "mechanism": "connection_pool_overflow",
        "fields": ["trafficPolicy.connectionPool.http.http1MaxPendingRequests"],
    },
    "advanced/scenario-J": {"status": "no_incident"},
    "advanced/scenario-K": {"status": "needs_evidence"},
    "advanced/scenario-L": {
        "status": "finding", "entity": "ledger-service", "mechanism": "upstream_error", "fields": [],
    },
    "advanced/scenario-P": {"status": "needs_evidence"},
    "advanced/scenario-Q": {
        "status": "finding", "entity": "DestinationRule/ledger-service", "mechanism": "connection_pool_overflow",
        "fields": ["trafficPolicy.connectionPool.tcp.maxConnections"],
    },
    "variants/stats-missing": {
        "status": "finding", "entity": "DestinationRule/ledger-service", "mechanism": "connection_pool_overflow",
        "fields": ["trafficPolicy.connectionPool.http.http1MaxPendingRequests"],
    },
}


def metric(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "rate": numerator / denominator if denominator else None}


def result_for(packet, expected):
    finding = packet["rules_finding"]
    attribution = packet["diagnosis"]["attribution"]
    cause = attribution.get("cause") or {}
    observed = {"status": finding["status"]}
    if observed["status"] == "finding":
        observed.update(entity=cause.get("object"), mechanism=cause.get("mechanism"),
                        fields=sorted(field["field"] for field in cause.get("fields", [])))

    rows = {row["id"]: row["kind"] for row in packet["evidence"]}
    kinds = {"trace": "span", "metric": "metric", "log": "log", "change": "change"}
    reachable = {record_id for record_id, kind in rows.items() if kind == "impact"}
    reachable.update(ref["id"] for ref in attribution["evidence"] if ref["dataset_id"] == packet["dataset_id"]
                     and ref["kind"] in kinds and rows.get(ref["id"]) == kinds[ref["kind"]])
    reachable.update(field["change_id"] for field in cause.get("fields", [])
                     if rows.get(field["change_id"]) == "change")
    cited = set(finding["evidence_ids"])
    return {
        "dataset": packet["dataset_id"], "expected": expected, "observed": observed, "matches": expected == observed,
        "supporting_paths": metric(len(cited & reachable), len(cited)), "window_coverage": packet["impact"]["coverage"],
    }


def evaluate(build_packet):
    examples = [result_for(build_packet(dataset), expected) for dataset, expected in LABELS.items()]
    attributed = [row for row in examples if row["observed"]["status"] == "finding"]
    insufficient = [row for row in examples if row["expected"]["status"] == "needs_evidence"]
    return {
        "label_source": "Team development labels from the challenge acceptance cases and fixtures",
        "attribution_precision": metric(sum(row["matches"] for row in attributed), len(attributed)),
        "correct_abstentions": metric(sum(row["matches"] for row in insufficient), len(insufficient)),
        "supporting_evidence_paths_resolved": metric(
            sum(row["supporting_paths"]["numerator"] for row in examples),
            sum(row["supporting_paths"]["denominator"] for row in examples),
        ),
        "attribution_coverage": metric(len(attributed), len(examples)),
        "examples": examples,
    }


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()
    from adapters.fixtures.evidence import build_packet

    report = evaluate(build_packet)
    print(json.dumps(report, indent=2))
    paths = report["supporting_evidence_paths_resolved"]
    return int(not all(row["matches"] for row in report["examples"]) or paths["numerator"] != paths["denominator"])


if __name__ == "__main__":
    raise SystemExit(main())
