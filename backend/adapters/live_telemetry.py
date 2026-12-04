"""Bounded read access to the local Prometheus, Loki, Tempo and change feeds."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPException
import json
import math
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from adapters.platform_tracing import span
from core.domain.dataset import DatasetInfo, ServiceEntry
from core.domain.telemetry import ChangeEvent, LogLine, MetricSeries, Span, TimeWindow


SOURCES = ("git", "gitops", "k8s_audit", "feature_flag")
MAX_BODY = 8 * 1024 * 1024
MAX_SERIES = 128
MAX_LOGS = 250
MAX_TRACES = 8
MAX_WINDOW = timedelta(hours=72)
TRACE_ID = re.compile(r"[0-9a-f]{32}")
METRIC_NAME = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]*")
SERVICE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
SPAN_KIND = dict(enumerate(("UNSPECIFIED", "INTERNAL", "SERVER", "CLIENT", "PRODUCER", "CONSUMER")))
SPAN_STATUS = {0: "UNSET", 1: "OK", 2: "ERROR"}


class TelemetryUnavailable(RuntimeError):
    def __init__(self, source):
        self.source = source
        super().__init__(f"{source} could not supply usable telemetry for this query")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _read_json(origin, path, params, source, *, missing_ok=False):
    url = f"{origin.rstrip('/')}{path}"
    if params:
        url = f"{url}?{urlencode(params)}"
    try:
        with span(f"tool.query.{source}"):
            with build_opener(_NoRedirect()).open(Request(url, headers={"Accept": "application/json"}), timeout=2) as response:
                body = response.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            raise TelemetryUnavailable(source)
        data = json.loads(body)
        if not isinstance(data, dict):
            raise TelemetryUnavailable(source)
        return data
    except HTTPError as exc:
        if missing_ok and exc.code == 404:
            return {}
        raise TelemetryUnavailable(source) from exc
    except (OSError, ValueError, HTTPException) as exc:
        raise TelemetryUnavailable(source) from exc


def _digest(parts):
    return sha256(json.dumps(parts, sort_keys=True, ensure_ascii=True).encode()).hexdigest()[:24]


def _nanoseconds(at):
    delta = at - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return ((delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds) * 1_000


def _moment(raw):
    seconds, nanos = divmod(int(raw), 1_000_000_000)
    return datetime.fromtimestamp(seconds, tz=timezone.utc) + timedelta(microseconds=nanos // 1_000)


def _otlp_attrs(items):
    return {item["key"]: next(iter(item["value"].values()), None) for item in items}


def _enum(value, numbers, prefix):
    if isinstance(value, str) and value.startswith(prefix):
        return value.removeprefix(prefix)
    return numbers.get(int(value or 0), numbers[0])


@dataclass(frozen=True)
class LiveConfig:
    prometheus: str
    loki: str
    tempo: str
    service: str
    owner: str
    metrics: tuple[str, ...]
    change_directory: Path | None

    def __post_init__(self):
        for origin in (self.prometheus, self.loki, self.tempo):
            url = urlsplit(origin)
            if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
                raise ValueError("live telemetry origins must be HTTP URLs without credentials")
            if url.path not in ("", "/") or url.query or url.fragment:
                raise ValueError("live telemetry URLs must be origins")
        if not SERVICE_NAME.fullmatch(self.service):
            raise ValueError("live service must be a lowercase service identifier")
        if not self.metrics or len(self.metrics) > 32 or not all(METRIC_NAME.fullmatch(name) for name in self.metrics):
            raise ValueError("live metrics must be between one and 32 Prometheus metric names")


class LiveTelemetry:
    def __init__(self, config, clock):
        self.config = config
        self.clock = clock
        self.dataset_id = f"live/{config.service}"

    def datasets(self):
        return (self.dataset_id,)

    def describe(self, dataset_id):
        end = self.clock.now()
        return DatasetInfo(dataset_id, TimeWindow(end - MAX_WINDOW, end))

    def services(self, dataset_id):
        return (ServiceEntry(self.config.service, self.config.owner, True),)

    def requests(self, dataset_id, window):
        return ()

    @staticmethod
    def _bound(window):
        if window.end - window.start > MAX_WINDOW:
            raise ValueError("live queries may cover at most 72 hours")

    def all_series(self, dataset_id, window):
        return self._series(dataset_id, window, self.config.metrics)

    def series(self, dataset_id, name, window, matchers=None):
        if name not in self.config.metrics:
            return ()
        return tuple(item for item in self._series(dataset_id, window, (name,))
                     if all(item.labels.get(key) == value for key, value in (matchers or {}).items()))

    def _series(self, dataset_id, window, names):
        self._bound(window)
        if window.start == window.end:
            return ()
        seconds = math.ceil((window.end - window.start).total_seconds()) + 1
        selector = f'{{__name__=~"{"|".join(names)}",service_name="{self.config.service}"}}[{seconds}s]'
        payload = _read_json(self.config.prometheus, "/api/v1/query", {
            "query": selector, "time": window.end.isoformat(), "timeout": "1s", "limit": MAX_SERIES + 1,
        }, "prometheus")
        try:
            data = payload["data"]
            if payload["status"] != "success" or data["resultType"] != "matrix" or len(data["result"]) > MAX_SERIES:
                raise TelemetryUnavailable("prometheus")
            results = []
            for result in data["result"]:
                labels = dict(result["metric"])
                name = labels.pop("__name__")
                if name not in names or labels.get("service_name") != self.config.service:
                    continue
                points = []
                for raw_time, raw_value in result["values"]:
                    at = datetime.fromtimestamp(float(raw_time), tz=timezone.utc)
                    value = float(raw_value)
                    if window.contains(at):
                        points.append((at, value if math.isfinite(value) else None))
                kind = "counter" if name.endswith(("_total", "_count", "_sum", "_bucket")) else "gauge"
                results.append(MetricSeries(dataset_id, f"PROM-{_digest([name, labels])}", name, labels, kind, tuple(points)))
            return tuple(results)
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TelemetryUnavailable("prometheus") from exc

    def logs(self, dataset_id, window, service=None, trace_id=None):
        self._bound(window)
        if window.start == window.end or service not in (None, self.config.service):
            return ()
        if trace_id is not None and not TRACE_ID.fullmatch(trace_id):
            return ()
        selector = f'{{service_name="{self.config.service}"}}'
        if trace_id:
            selector += f' | trace_id="{trace_id}"'
        payload = _read_json(self.config.loki, "/loki/api/v1/query_range", {
            "query": selector, "start": _nanoseconds(window.start), "end": _nanoseconds(window.end),
            "limit": MAX_LOGS + 1, "direction": "forward",
        }, "loki")
        try:
            data = payload["data"]
            if payload["status"] != "success" or data["resultType"] != "streams":
                raise TelemetryUnavailable("loki")
            found = {}
            count = 0
            for stream in data["result"]:
                for stamp, message, *metadata in stream["values"]:
                    count += 1
                    if count > MAX_LOGS:
                        raise TelemetryUnavailable("loki")
                    labels = {**stream["stream"], **(metadata[0] if metadata else {})}
                    at = _moment(stamp)
                    trace = labels.get("trace_id")
                    if not window.contains(at) or (trace_id and trace != trace_id):
                        continue
                    record_id = f"LOKI-{_digest([stamp, message, labels])}"
                    found[record_id] = LogLine(
                        dataset_id, record_id, at, self.config.service, labels.get("severity_text", ""),
                        message, trace, {**labels, "source.query": selector},
                    )
            return tuple(sorted(found.values(), key=lambda item: item.timestamp))
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TelemetryUnavailable("loki") from exc

    def spans(self, dataset_id, window, trace_id=None):
        self._bound(window)
        if window.start == window.end:
            return ()
        try:
            selector = f'{{ resource.service.name = "{self.config.service}" }}'
            if trace_id is None:
                result = _read_json(self.config.tempo, "/api/search", {
                    "q": selector, "start": int(window.start.timestamp()),
                    "end": math.ceil(window.end.timestamp()), "limit": MAX_TRACES + 1,
                }, "tempo")
                ids = tuple(dict.fromkeys(item["traceID"] for item in result.get("traces", [])))
                if len(ids) > MAX_TRACES:
                    raise TelemetryUnavailable("tempo")
            else:
                ids = (trace_id,)
            return tuple(span for trace in ids if TRACE_ID.fullmatch(trace)
                         for span in self._trace(dataset_id, window, trace))
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as exc:
            raise TelemetryUnavailable("tempo") from exc

    def _trace(self, dataset_id, window, trace_id):
        path = f"/api/traces/{trace_id}"
        entry = _read_json(self.config.tempo, path, {
            "start": int(window.start.timestamp()), "end": math.ceil(window.end.timestamp()),
        }, "tempo", missing_ok=True)
        if not entry:
            return ()
        groups = entry.get("batches", entry.get("resourceSpans"))
        if not isinstance(groups, list):
            raise TelemetryUnavailable("tempo")
        traces = {}
        matches_scope = False
        for group in groups:
            resource = _otlp_attrs(group.get("resource", {}).get("attributes", []))
            service = resource.get("service.name", "")
            for scope in group.get("scopeSpans", group.get("instrumentationLibrarySpans", [])):
                for raw in scope.get("spans", []):
                    start = _moment(raw["startTimeUnixNano"])
                    end = _moment(raw["endTimeUnixNano"])
                    if not window.contains(start) or not start <= end <= window.end:
                        continue
                    matches_scope = matches_scope or service == self.config.service
                    span_id = raw["spanId"]
                    attrs = _otlp_attrs(raw.get("attributes", []))
                    traces[span_id] = Span(
                        dataset_id, f"TEMPO-{trace_id}-{span_id}", trace_id, span_id,
                        raw.get("parentSpanId") or None, service,
                        _enum(raw.get("kind"), SPAN_KIND, "SPAN_KIND_"),
                        _enum(raw.get("status", {}).get("code"), SPAN_STATUS, "STATUS_CODE_"),
                        {**attrs, "span.name": raw.get("name"), "source.query": path}, start,
                        (end - start).total_seconds() * 1_000,
                    )
        return tuple(traces.values()) if matches_scope else ()

    def _sources(self):
        directory = self.config.change_directory
        if directory is None:
            return ()
        return tuple((source, directory / f"{source}.jsonl") for source in SOURCES
                     if (directory / f"{source}.jsonl").is_file())

    def sources_searched(self, dataset_id):
        return tuple(source for source, path in self._sources())

    def environment(self, dataset_id):
        return {"change_sources_missing": sorted(set(SOURCES) - set(self.sources_searched(dataset_id)))}

    def changes(self, dataset_id, window):
        if window.end - window.start > timedelta(days=31):
            raise ValueError("live change queries may cover at most 31 days")
        found = {}
        for source, path in self._sources():
            try:
                with path.open("rb") as feed:
                    content = feed.read(MAX_BODY + 1)
                if len(content) > MAX_BODY:
                    raise TelemetryUnavailable(source)
                for line in content.splitlines():
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    at = datetime.fromisoformat(record["at"])
                    available = datetime.fromisoformat(record.get("available_at", record["at"]))
                    if not window.contains(at) or not (at <= available < window.end):
                        continue
                    event = ChangeEvent(dataset_id, f"{source}:{record['id']}", source, at,
                                        {**record["attributes"], "available_at": available.isoformat()})
                    found[event.id] = event
            except (OSError, KeyError, TypeError, ValueError) as exc:
                raise TelemetryUnavailable(source) from exc
        return tuple(sorted(found.values(), key=lambda item: item.at))
