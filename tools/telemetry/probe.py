"""A local workload that emits one correlated log and span per successful sample."""

import json
import os
import secrets
import time
from http import HTTPStatus
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.request import ProxyHandler, Request, build_opener


SERVICE = "cha-bagan-probe"
METRIC = "cha_bagan_probe_requests_total"
OTLP_TIMEOUT = 3
RESPONSE_LIMIT = 64 * 1024


class CollectorError(RuntimeError):
    """The Collector did not accept the entire payload."""


def attribute(key, value):
    return {"key": key, "value": {"stringValue": value}}


class ProbeServer(ThreadingHTTPServer):
    def __init__(self, address, collector):
        self.collector = collector.rstrip("/")
        self.opener = build_opener(ProxyHandler({}))
        self._requests_total = 0
        self._count_lock = Lock()
        super().__init__(address, ProbeHandler)

    def count(self):
        with self._count_lock:
            return self._requests_total

    def _publish(self, signal, payload, rejected_key):
        request = Request(
            f"{self.collector}/v1/{signal}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=OTLP_TIMEOUT) as response:
                body = response.read(RESPONSE_LIMIT + 1)
                if response.status != HTTPStatus.OK or len(body) > RESPONSE_LIMIT:
                    raise ValueError("Unexpected OTLP response")
            partial = json.loads(body or b"{}").get("partialSuccess") or {}
            if int(partial.get(rejected_key, 0)):
                raise ValueError("Partial OTLP rejection")
        except (OSError, HTTPException, ValueError, TypeError, AttributeError) as exc:
            raise CollectorError(f"Collector did not accept {signal}") from exc

    def sample(self):
        started = time.time_ns()
        trace_id = secrets.token_hex(16)
        span_id = secrets.token_hex(8)
        probe_id = secrets.token_hex(16)
        stamped = str(max(time.time_ns(), started + 1))
        resource = {"attributes": [attribute("service.name", SERVICE)]}
        scope = {"name": SERVICE}
        correlation = {
            "traceId": trace_id,
            "spanId": span_id,
            "attributes": [attribute("probe.id", probe_id)],
        }
        span = {
            **correlation,
            "name": "cha-bagan.probe",
            "kind": 2,
            "startTimeUnixNano": str(started),
            "endTimeUnixNano": stamped,
            "status": {"code": 1},
        }
        log = {
            **correlation,
            "timeUnixNano": stamped,
            "observedTimeUnixNano": stamped,
            "severityNumber": 9,
            "severityText": "INFO",
            "body": {"stringValue": f"cha-bagan telemetry probe {probe_id}"},
        }
        self._publish("traces", {"resourceSpans": [
            {"resource": resource, "scopeSpans": [{"scope": scope, "spans": [span]}]},
        ]}, "rejectedSpans")
        self._publish("logs", {"resourceLogs": [
            {"resource": resource, "scopeLogs": [{"scope": scope, "logRecords": [log]}]},
        ]}, "rejectedLogRecords")
        with self._count_lock:
            self._requests_total += 1
            count = self._requests_total
        return {"trace_id": trace_id, "span_id": span_id, "probe_id": probe_id, "requests_total": count}


class ProbeHandler(BaseHTTPRequestHandler):
    timeout = 10

    def _respond(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        metrics = (
            f"# HELP {METRIC} Synthetic requests whose log and trace the Collector accepted.\n"
            f"# TYPE {METRIC} counter\n"
            f'{METRIC}{{service_name="{SERVICE}"}} {self.server.count()}\n'
        )
        self._respond(HTTPStatus.OK, "text/plain; version=0.0.4; charset=utf-8", metrics.encode("utf-8"))

    def do_POST(self):
        if self.path != "/sample":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            body = self.server.sample()
        except CollectorError as exc:
            self._respond(HTTPStatus.BAD_GATEWAY, "application/json", json.dumps({"error": str(exc)}).encode("utf-8"))
            return
        self._respond(HTTPStatus.OK, "application/json", json.dumps(body).encode("utf-8"))


if __name__ == "__main__":
    bind = os.environ.get("PROBE_BIND", "127.0.0.1")
    port = int(os.environ.get("PROBE_PORT", "18080"))
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4318")
    with ProbeServer((bind, port), endpoint) as server:
        server.serve_forever()
