"""One read-only discriminator on an incident's fixed scope, dataset and cutoff."""
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path


def pin_cohorts(packet):
    """Capture four independently observed treatment groups before the run starts."""
    path = os.environ.get("AGENT_COHORT_FILE", "")
    if not path:
        return []
    try:
        with Path(path).open("rb") as source:
            raw = source.read(65537)
        if len(raw) > 65536:
            return []
        document = json.loads(raw)
        if (document["dataset_id"] != packet["dataset_id"] or document["scope"] != packet["scope"] or
                document["source"] not in ("controlled-supplement", "measured-workload")):
            return []
        cutoff = datetime.fromisoformat(packet["cutoff"])
        start, end, available = [datetime.fromisoformat(document[k]) for k in
                                 ("window_start", "window_end", "available_at")]
        if not start < end <= available <= cutoff:
            return []
        identifiers = {key: document[key] for key in ("flag_object", "config_object")}
        if not all(isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9._/-]{1,120}", v) for v in identifiers.values()):
            return []
        for key, kind in (("flag_object", "feature_flag"), ("config_object", "k8s_audit")):
            matching = [change for change in packet["evidence"] if change["kind"] == "change"
                        and change.get("source") == kind and change.get("object_name") == identifiers[key]]
            if not matching or not all(change.get("at") and datetime.fromisoformat(change["at"]) <= start
                                       for change in matching):
                return []
        cells = document["cells"]
        groups = {(v["flag"], v["config"]) for v in cells}
        if len(cells) != 4 or groups != {(f, c) for f in ("on", "off") for c in ("old", "new")}:
            return []
        result = []
        canonical = hashlib.sha256(raw).hexdigest()
        for cell in cells:
            total, failed, reason = cell["eligible"], cell["failed"], cell["rejection"]
            if (type(total) is not int or type(failed) is not int or not 0 <= failed <= total
                    or reason not in ("none", "duplicate-key", "limit-exceeded", "other")):
                return []
            result.append({"kind": "metric", "name": "ledger_rejections_by_treatment",
                           "id": f"cohort:{canonical}:{cell['flag']}:{cell['config']}",
                           "eligible": total, "failed": failed, "flag": cell["flag"], "config": cell["config"],
                           **identifiers, "rejection": reason, "source": document["source"], "available_at": available.isoformat(),
                           "window_start": start.isoformat(), "window_end": end.isoformat()})
        return result
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return []


def targeted_read(packet, finding):
    query = finding["evidence_query"]
    rows = packet["evidence"]
    changes = [row for row in rows if row["kind"] == "change"]
    ids = []
    source = "pinned incident evidence"
    if query["name"] == "rejections_by_flag_and_config":
        if (any(row.get("object_kind") == "FeatureFlag" for row in changes) and
                any(row.get("object_kind", "").lower() == "configmap" and row.get("verb") == "patch" for row in changes)):
            cohorts = packet.get("pinned_cohorts", [])
            ids = [row["id"] for row in cohorts]
            if cohorts:
                source = cohorts[0]["source"]
    elif query["name"] == "join_logs_to_spans":
        pairs = {}
        for row in rows:
            if row["kind"] in ("log", "span") and row.get("trace_id"):
                pairs.setdefault(row["trace_id"], {}).setdefault(row["kind"], row["id"])
        for pair in pairs.values():
            if "log" in pair and "span" in pair:
                ids.extend([pair["log"], pair["span"]])
                if len(ids) == 16:
                    break
    elif query["name"] == "post_apply_signals" and packet.get("failed_recovery"):
        ids = [r["id"] for r in rows if r["kind"] in ("impact", "metric")][:16]
    return {"query": query["name"], "prediction_a": query["prediction_a"], "prediction_b": query["prediction_b"],
            "scope": packet["scope"], "cutoff": packet["cutoff"], "status": "observed" if ids else "unavailable",
            "source": source if ids else None,
            "evidence_ids": ids}


def fallback_inputs(packet, reason, finding):
    context = {"reason": reason, "summary": finding.get("summary", ""), "question": finding.get("missing_evidence", ""),
               "alternative": finding.get("alternative", "")}
    if finding.get("evidence_query"):
        measurement = targeted_read(packet, finding)
        context["measurement"] = measurement
        if measurement["query"] == "rejections_by_flag_and_config" and measurement["evidence_ids"]:
            packet = {**packet, "evidence": packet["evidence"] + packet["pinned_cohorts"]}
    return packet, context
