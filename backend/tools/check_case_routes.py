"""Check the deployed Django read path for corrected A–H, I–Q and the variants."""

import argparse
import json
import string
from urllib.request import ProxyHandler, build_opener


COUNTS = {
    "A": (4_260, 30_000), "B": (18, 25_758), "C": (105, 21_000),
    "D": (1_200, 30_000), "E": (12, 30_000), "F": (4_260, 30_000),
    "G": (4_260, 30_000), "H": (19_704, 30_000),
}
SOURCES = {"git", "gitops", "k8s_audit", "feature_flag"}
VARIANTS = {
    "http2", "ambient-waypoint", "stats-missing", "outlier-partial", "outlier-full", "latency-queueing",
    "gitops-revert-conflict", "gitops-sync-window", "gitops-flux-slow", "authorship-ambiguity",
}
HTTP = build_opener(ProxyHandler({}))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(origin, path):
    with HTTP.open(f"{origin}{path}", timeout=30) as response:
        return json.load(response)


def check_baseline(case, result):
    indicator, evidence = result["indicator"], result["attribution"]
    require((indicator["errors"], indicator["valid"]) == COUNTS[case], "eligible payment counts")
    if case == "A":
        require(len(evidence["cause"]["fields"]) == 2, "both changed fields")
        require({item["kind"] for item in evidence["evidence"]} >= {"metric", "log", "trace"}, "causal evidence")
    if case == "D":
        require(result["amplification"]["load_amplification"] == 1.08, "retry amplification")
    if case == "E":
        require(evidence["blast_radius"]["affected"] == 1, "single replica")
    if case == "H":
        require(evidence["prior_remediation"]["outcome"] == "worse" and not evidence["repeat_allowed"],
                "keep the failed rollback from repeating")


def check_advanced(case, result):
    evidence = result["attribution"]
    require(result["indicator_basis"] == "series" and set(evidence["sources_searched"]) == SOURCES,
            "series and four change feeds")
    checks = {
        "I": lambda: evidence["cause"]["object"] == "DestinationRule/ledger-service" and evidence["ruled_out"],
        "J": lambda: not result["incident"] and evidence["latent_risks"],
        "K": lambda: evidence["status"] == "NEEDS_REVIEW" and evidence["question"],
        "L": lambda: evidence["cause"]["kind"] == "dependency" and not evidence["cause"]["fields"],
        "M": lambda: evidence["prior_remediation"]["outcome"] == "not_recovered" and not evidence["repeat_allowed"],
        "N": lambda: result["latency"]["alert"]["route"] == "ticket" and result["alert"]["route"] == "none",
        "O": lambda: any("15 alert(s)" in note for note in evidence["notes"]),
        "P": lambda: evidence["status"] == "NEEDS_REVIEW" and evidence["cause"] is None and evidence["gaps"],
        "Q": lambda: {item["where"] for item in evidence["untrusted_instructions"]} == {"change message", "log line"},
    }
    if case in checks:
        require(checks[case](), "scenario-specific read behavior")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:8080")
    origin = parser.parse_args().origin.rstrip("/")
    catalog = set(read(origin, "/api/datasets")["datasets"])
    cases = [(case, f"{'corrected' if case in COUNTS else 'advanced'}/scenario-{case}")
             for case in string.ascii_uppercase[:17]]
    cases.extend((variant, f"variants/{variant}") for variant in sorted(VARIANTS))
    failures = []
    for case, dataset in cases:
        try:
            require(dataset in catalog, "dataset is missing from the app catalog")
            result = read(origin, f"/api/datasets/{dataset}/diagnosis")
            require(result["dataset_id"] == dataset, "response is for a different dataset")
            verify = check_baseline if case in COUNTS else check_advanced
            verify(case, result)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            failures.append(case)
            print(f"FAIL {case}: {exc}", flush=True)
        else:
            print(f"PASS {case}: {result['attribution']['status']}", flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
