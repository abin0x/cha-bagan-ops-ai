"""Best-effort, bounded OTLP tracing for the commander and its adapters."""

from contextlib import contextmanager
from contextvars import ContextVar
from http.client import HTTPException
import json
import os
from queue import Full, Queue
import secrets
from threading import Lock, Thread
import time
from urllib.request import ProxyHandler, Request, build_opener


_PENDING = Queue(maxsize=64)
_LOCK = Lock()
_PARENT = ContextVar("platform_trace_parent", default=None)
_THREAD = None
_DROPPED = 0


def dropped():
    with _LOCK:
        return _DROPPED


def _drop():
    global _DROPPED
    with _LOCK:
        _DROPPED += 1


def _export():
    opener = build_opener(ProxyHandler({}))
    while True:
        endpoint, record = _PENDING.get()
        body = {"resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "cha-bagan-commander"}}]},
            "scopeSpans": [{"scope": {"name": "cha-bagan-platform"}, "spans": [record]}],
        }]}
        try:
            request = Request(endpoint, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            with opener.open(request, timeout=1) as response:
                reply = json.loads(response.read(4096) or b"{}")
            if (reply.get("partialSuccess") or {}).get("rejectedSpans"):
                _drop()
        except (OSError, ValueError, HTTPException, AttributeError):
            _drop()
        finally:
            _PENDING.task_done()


def _submit(endpoint, record):
    global _THREAD
    with _LOCK:
        if _THREAD is None:
            worker = Thread(target=_export, name="platform-otlp", daemon=True)
            try:
                worker.start()
            except RuntimeError:
                return
            _THREAD = worker
    try:
        _PENDING.put_nowait((endpoint, record))
    except Full:
        _drop()


@contextmanager
def span(name):
    """Record timings and status while leaving customer and model payloads out of spans."""
    origin = os.environ.get("PLATFORM_OTLP_ORIGIN", "").rstrip("/")
    if not origin:
        yield
        return
    parent = _PARENT.get()
    trace_id = parent[0] if parent else secrets.token_hex(16)
    span_id = secrets.token_hex(8)
    token = _PARENT.set((trace_id, span_id))
    started = time.time_ns()
    status = 1
    try:
        yield
    except Exception:
        status = 2
        raise
    finally:
        _PARENT.reset(token)
        record = {
            "traceId": trace_id, "spanId": span_id, "name": name, "kind": 1,
            "startTimeUnixNano": str(started), "endTimeUnixNano": str(max(started, time.time_ns())),
            "status": {"code": status},
        }
        if parent:
            record["parentSpanId"] = parent[1]
        _submit(f"{origin}/v1/traces", record)
