"""Send one probe and verify its three signals in the real telemetry backends."""

import argparse
import base64
import json
import math
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener


METRIC = "cha_bagan_probe_requests_total"
SERVICE = "cha-bagan-probe"
HTTP = build_opener(ProxyHandler({}))


def query(origin, path, *, params=None, post=False):
    url = origin.rstrip("/") + path
    if params:
        url += "?" + urlencode(params)
    request = Request(url, data=b"" if post else None, headers={"Accept": "application/json"})
    with HTTP.open(request, timeout=8 if post else 4) as response:
        return json.load(response)


def wait_for(description, timeout, read):
    deadline = time.monotonic() + timeout
    reason = "matching signal did not arrive"
    while time.monotonic() < deadline:
        try:
            value = read()
            if value is not None:
                return value
            reason = "matching signal did not arrive"
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            reason = str(exc)
        time.sleep(1)
    raise RuntimeError(f"{description} timed out after {timeout:g}s ({reason})")


def read_counter(origin, minimum=None):
    selector = f'{METRIC}{{service_name="{SERVICE}",telemetry_path="collector",job="cha-bagan-collector"}}'
    payload = query(origin, "/api/v1/query", params={"query": selector})
    if payload.get("status") != "success":
        raise RuntimeError(f"Prometheus rejected query for {METRIC}")
    rows = payload["data"]["result"]
    if len(rows) > 1:
        raise RuntimeError(f"Expected a single {METRIC} series, received {len(rows)}")
    if rows:
        value = float(rows[0]["value"][1])
        if math.isfinite(value) and (minimum is None or value >= minimum):
            return value
    return None


def read_log(origin, sample, start_ns):
    # Both fields are produced by the probe. Loki maps the OTLP attribute to probe_id.
    selector = f'{{service_name="{SERVICE}"}} | probe_id="{sample["probe_id"]}" | trace_id="{sample["trace_id"]}"'
    payload = query(origin, "/loki/api/v1/query_range", params={
        "query": selector, "start": start_ns, "end": time.time_ns(), "limit": 5,
    })
    if payload.get("status") != "success":
        raise RuntimeError("Loki rejected the probe query")
    for stream in payload["data"]["result"]:
        for timestamp, body, *_metadata in stream["values"]:
            if body == f'cha-bagan telemetry probe {sample["probe_id"]}' and int(timestamp) >= start_ns:
                return timestamp
    return None


def matches_id(actual, expected):
    return actual in (expected, base64.b64encode(bytes.fromhex(expected)).decode("ascii"))


def read_trace(origin, sample):
    payload = query(origin, f'/api/traces/{sample["trace_id"]}')
    for resource_spans in payload.get("batches", payload.get("resourceSpans", [])):
        attributes = resource_spans.get("resource", {}).get("attributes", [])
        if not any(
            item["key"] == "service.name" and item["value"].get("stringValue") == SERVICE
            for item in attributes
        ):
            continue
        for scope in resource_spans.get("scopeSpans", []):
            for span in scope["spans"]:
                if (
                    span.get("name") == "cha-bagan.probe"
                    and matches_id(span.get("traceId"), sample["trace_id"])
                    and matches_id(span.get("spanId"), sample["span_id"])
                    and any(
                        item["key"] == "probe.id" and item["value"].get("stringValue") == sample["probe_id"]
                        for item in span.get("attributes", [])
                    )
                ):
                    return span["name"]
    return None


def read_application(origin, sample):
    payload = query(origin, "/observations", params={"dataset": f"live/{SERVICE}", "trace_id": sample["trace_id"]})
    matching_metric = any(
        metric["name"] == METRIC and metric.get("value") is not None
        and metric["value"] >= sample["requests_total"] for metric in payload["metrics"]
    )
    matching_log = any(
        log.get("trace_id") == sample["trace_id"] and log.get("probe_id") == sample["probe_id"]
        for log in payload["logs"]
    )
    matching_span = any(
        span.get("trace_id") == sample["trace_id"] and matches_id(span.get("span_id"), sample["span_id"])
        and span["attributes"].get("probe.id") == sample["probe_id"] for span in payload["spans"]
    )
    if matching_metric and matching_log and matching_span and payload["coverage"]["metrics"]["state"] == "fresh":
        return payload["dataset_id"]
    return None


def read_platform_trace(origin):
    found = query(origin, "/api/search", params={
        "q": '{ resource.service.name = "cha-bagan-commander" && name = "tool.query.prometheus" }',
        "limit": 5,
    })
    for found_trace in found.get("traces", []):
        trace = query(origin, f"/api/traces/{found_trace['traceID']}")
        names = {span.get("name") for group in trace.get("batches", trace.get("resourceSpans", []))
                 for scope in group.get("scopeSpans", []) for span in scope.get("spans", [])}
        if {"stage.observe", "stage.correlate", "tool.query.prometheus"} <= names:
            return found_trace["traceID"]
    return None


def check(args):
    before = wait_for("Prometheus baseline scrape", args.timeout, lambda: read_counter(args.prometheus))
    start_ns = time.time_ns()
    sample = query(args.probe, "/sample", post=True)
    for field, pattern in (
        ("trace_id", r"[a-f0-9]{32}"),
        ("span_id", r"[a-f0-9]{16}"),
        ("probe_id", r"[a-f0-9-]{16,36}"),
    ):
        if not re.fullmatch(pattern, sample[field]):
            raise RuntimeError(f"Probe returned an invalid {field}")
    if sample["requests_total"] <= before:
        raise RuntimeError("Probe counter reset between the baseline scrape and the sample")

    checks = (
        ("Prometheus", lambda: wait_for(
            "Prometheus probe counter", args.timeout,
            lambda: read_counter(args.prometheus, sample["requests_total"]),
        )),
        ("Loki", lambda: wait_for(
            "Loki log matching probe and trace IDs", args.timeout,
            lambda: read_log(args.loki, sample, start_ns),
        )),
        ("Tempo", lambda: wait_for(
            "Tempo span matching probe and trace IDs", args.timeout,
            lambda: read_trace(args.tempo, sample),
        )),
    )
    if args.app:
        checks += (("Django live observations", lambda: wait_for(
            "Django metric, log and trace for the same probe", args.timeout,
            lambda: read_application(args.app, sample),
        )),)
    if args.platform_tracing:
        checks += (("Commander stage and tool trace", lambda: wait_for(
            "Commander OTLP trace", args.timeout, lambda: read_platform_trace(args.tempo),
        )),)
    print(f'Probe {sample["probe_id"]} · trace {sample["trace_id"]} · counter baseline {before:g}', flush=True)
    failures = []
    for name, run in checks:
        try:
            observed = run()
            print(f"PASS {name} · {observed}", flush=True)
        except RuntimeError as exc:
            failures.append(f"{name}: {exc}")
    if failures:
        raise RuntimeError("\n".join(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", default="http://127.0.0.1:18080")
    parser.add_argument("--prometheus", default="http://127.0.0.1:9090")
    parser.add_argument("--loki", default="http://127.0.0.1:3100")
    parser.add_argument("--tempo", default="http://127.0.0.1:3200")
    parser.add_argument("--app", help="also verify the live Django observations route at this origin")
    parser.add_argument("--platform-tracing", action="store_true", help="check the commander stage and tool trace")
    parser.add_argument("--timeout", type=float, default=45, help="seconds to wait for each signal")
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be positive and finite")
    try:
        check(args)
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        print(f"Telemetry check failed · {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
