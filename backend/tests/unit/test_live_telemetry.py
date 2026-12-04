"""The live adapters use bounded queries and preserve stable evidence identities."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from adapters import live_telemetry
from adapters.clock.clocks import FixtureClock
from adapters.live_telemetry import LiveConfig, LiveTelemetry, TelemetryUnavailable
from core.domain.telemetry import TimeWindow


NOW = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
START = NOW - timedelta(minutes=2)
WINDOW = TimeWindow(START, NOW)
DATASET = "live/payments-api"
TRACE = "0123456789abcdef" * 2
METRIC = "istio_requests_total"


@pytest.fixture
def reader(tmp_path):
    return LiveTelemetry(LiveConfig(
        "http://localhost:9090", "http://localhost:3100", "http://localhost:3200",
        "payments-api", "payments", (METRIC,), tmp_path,
    ), FixtureClock(NOW))


def test_prometheus_queries_a_scoped_matrix_and_stays_inside_cutoff(monkeypatch, reader):
    def query(origin, path, params, source):
        assert (path, source) == ("/api/v1/query", "prometheus")
        assert params["query"] == '{__name__=~"istio_requests_total",service_name="payments-api"}[121s]'
        assert params["time"] == NOW.isoformat()
        return {"status": "success", "data": {"resultType": "matrix", "result": [{
            "metric": {"__name__": METRIC, "service_name": "payments-api", "reporter": "destination"},
            "values": [[START.timestamp(), "42"], [NOW.timestamp(), "99"]],
        }]}}

    monkeypatch.setattr(live_telemetry, "_read_json", query)
    (series,) = reader.series(DATASET, METRIC, WINDOW, {"reporter": "destination"})
    assert series.points == ((START, 42),)
    assert series.kind == "counter"
    assert reader.all_series(DATASET, WINDOW)[0].id == series.id
    assert reader.series(DATASET, "other", WINDOW) == ()


def test_logs_and_traces_share_exact_correlation_and_deduplicate(monkeypatch, reader):
    stamp = int(START.timestamp()) * 1_000_000_000
    values = [[str(stamp), "payment error", {"trace_id": TRACE, "request_id": "rq-1"}]] * 2

    def query(origin, path, params, source, **options):
        if source == "loki":
            assert params["query"].endswith(f'| trace_id="{TRACE}"')
            return {"status": "success", "data": {"resultType": "streams", "result": [{
                "stream": {"service_name": "payments-api"}, "values": values,
            }]}}
        assert path == f"/api/traces/{TRACE}"
        assert params == {"start": int(START.timestamp()), "end": int(NOW.timestamp())}
        return {"batches": [{"resource": {"attributes": [
            {"key": "service.name", "value": {"stringValue": "payments-api"}},
        ]}, "scopeSpans": [{"spans": [{
            "spanId": "ab" * 8, "startTimeUnixNano": str(stamp), "endTimeUnixNano": str(stamp + 1_000_000),
            "kind": "SPAN_KIND_SERVER", "name": "POST /payments", "status": {"code": "STATUS_CODE_ERROR"},
        }]}]}]}

    monkeypatch.setattr(live_telemetry, "_read_json", query)
    (log,) = reader.logs(DATASET, WINDOW, trace_id=TRACE)
    (span,) = reader.spans(DATASET, WINDOW, trace_id=TRACE)
    assert log.trace_id == span.trace_id == TRACE
    assert log.attributes["request_id"] == "rq-1"
    assert span.kind == "SERVER" and span.status == "ERROR" and span.duration_ms == 1
    assert reader.spans(DATASET, WINDOW, trace_id="unknown") == ()


def test_change_sources_are_named_and_revisions_respect_availability(reader, tmp_path):
    (tmp_path / "git.jsonl").write_text(json.dumps({
        "id": "change-1", "at": START.isoformat(), "available_at": NOW.isoformat(),
        "attributes": {"commit_sha": "abc123"},
    }) + "\n", encoding="utf-8")
    assert reader.changes(DATASET, WINDOW) == ()
    (event,) = reader.changes(DATASET, TimeWindow(START, NOW + timedelta(seconds=1)))
    assert event.id == "git:change-1"
    assert reader.sources_searched(DATASET) == ("git",)
    assert reader.environment(DATASET)["change_sources_missing"] == ["feature_flag", "gitops", "k8s_audit"]


def test_query_overflow_is_an_explicit_unavailable_source(monkeypatch, reader):
    payload = {"status": "success", "data": {"resultType": "matrix", "result": [{}] * 129}}
    monkeypatch.setattr(live_telemetry, "_read_json", lambda *args: payload)
    with pytest.raises(TelemetryUnavailable, match="prometheus"):
        reader.all_series(DATASET, WINDOW)
