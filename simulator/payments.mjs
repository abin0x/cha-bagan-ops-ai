// Synthetic payments-api for live checks. No real money, cards or gateways: every payment is simulated.
//
// It models the path the backend watches: gateway-edge → payments-api → (Envoy connection pool) → ledger-service.
// It exposes Istio/Envoy-shaped Prometheus metrics on /metrics, sends a sample of failed requests to the
// OpenTelemetry Collector as OTLP logs and traces, and records every configuration change it is asked to make
// as Git and GitOps change events (JSONL), so the attribution engine can find the change behind a failure.
//
//   node simulator/payments.mjs            → http://127.0.0.1:18080  (control page at /)
//
// Environment:
//   SIM_PORT=18080  SIM_BIND=127.0.0.1
//   OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318   (unset or unreachable: telemetry export is skipped, counted)
//   SIM_CHANGE_DIR=simulator/changes                      (git.jsonl, gitops.jsonl, k8s_audit.jsonl, feature_flag.jsonl)
//   SIM_SYNC_DELAY_MS=5000                                (GitOps applies a committed change after this delay)
//   SIM_LOGS_PER_SECOND=0.5                               (failed-request logs exported; the backend reads ≤250 per window)

import { createServer } from "node:http";
import { randomBytes } from "node:crypto";
import { appendFileSync, mkdirSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { randomPayment, maybeDecline } from "./random-payment.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.SIM_PORT ?? 18080);
const BIND = process.env.SIM_BIND ?? "127.0.0.1";
const OTLP = (process.env.OTEL_EXPORTER_OTLP_ENDPOINT ?? "").replace(/\/$/, "");
const CHANGE_DIR = resolve(process.env.SIM_CHANGE_DIR ?? join(HERE, "changes"));
const SYNC_DELAY_MS = Number(process.env.SIM_SYNC_DELAY_MS ?? 5000);
const LOGS_PER_SECOND = Number(process.env.SIM_LOGS_PER_SECOND ?? 0.5);
const BACKEND = (process.env.SIM_BACKEND_ORIGIN ?? "http://127.0.0.1:8080").replace(/\/$/, "");
const CONSOLE_URL = process.env.SIM_CONSOLE_URL ?? "http://localhost:3000/incidents";

const SERVICE = "payments-api";
const UPSTREAM = "ledger-service";
const CLUSTER = `outbound|8080||${UPSTREAM}.payments.svc.cluster.local`;
const BUCKETS = [5, 10, 25, 50, 100, 200, 300, 500, 1000, 2500, 5000];

/* ---------------- Configuration (what a fault changes) ---------------- */

// Each knob maps to the mesh object and field a real change would touch.
const KNOBS = {
  maxConnections: { kind: "DestinationRule", name: UPSTREAM, field: "trafficPolicy.connectionPool.tcp.maxConnections", path: "destinationrules/ledger-service.yaml", initial: 200 },
  http1MaxPendingRequests: { kind: "DestinationRule", name: UPSTREAM, field: "trafficPolicy.connectionPool.http.http1MaxPendingRequests", path: "destinationrules/ledger-service.yaml", initial: 1024 },
  retryAttempts: { kind: "VirtualService", name: "payments-to-ledger", field: "http[0].retries.attempts", path: "virtualservices/payments-to-ledger.yaml", initial: 0 },
  ledgerErrorRate: { kind: "Deployment", name: UPSTREAM, field: "ledger.simulated_error_rate", path: null, initial: 0 },
  ledgerLatencyMs: { kind: "Deployment", name: UPSTREAM, field: "ledger.simulated_latency_ms", path: null, initial: 240 },
};
const config = Object.fromEntries(Object.entries(KNOBS).map(([k, v]) => [k, v.initial]));
const pendingChanges = []; // committed, not yet synced
const changeLog = []; // newest last, for the control page

/* ---------------- Metrics ---------------- */

const counters = new Map(); // key: name{labels} → value
const inc = (name, labels, by = 1) => {
  const key = `${name}{${Object.entries({ ...labels, service_name: SERVICE }).map(([k, v]) => `${k}="${v}"`).join(",")}}`;
  counters.set(key, (counters.get(key) ?? 0) + by);
};
const latency = { buckets: BUCKETS.map(() => 0), inf: 0, sum: 0, count: 0 };
const observe = (ms) => {
  BUCKETS.forEach((b, i) => { if (ms <= b) latency.buckets[i] += 1; });
  latency.inf += 1;
  latency.sum += ms;
  latency.count += 1;
};

function metricsText() {
  const dest = `reporter="destination",destination_service="${SERVICE}",service_name="${SERVICE}"`;
  const lines = [
    "# HELP istio_requests_total Requests, as an Istio sidecar reports them.",
    "# TYPE istio_requests_total counter",
    ...[...counters].filter(([k]) => k.startsWith("istio_requests_total")).map(([k, v]) => `${k} ${v}`),
    "# HELP istio_request_duration_milliseconds Request duration at the destination.",
    "# TYPE istio_request_duration_milliseconds histogram",
    ...BUCKETS.map((b, i) => `istio_request_duration_milliseconds_bucket{${dest},le="${b}"} ${latency.buckets[i]}`),
    `istio_request_duration_milliseconds_bucket{${dest},le="+Inf"} ${latency.inf}`,
    `istio_request_duration_milliseconds_sum{${dest}} ${latency.sum.toFixed(1)}`,
    `istio_request_duration_milliseconds_count{${dest}} ${latency.count}`,
    "# HELP envoy_cluster_upstream_rq_pending_overflow Requests refused because the pending queue was full.",
    "# TYPE envoy_cluster_upstream_rq_pending_overflow counter",
    `envoy_cluster_upstream_rq_pending_overflow{cluster_name="${CLUSTER}",service_name="${SERVICE}"} ${counters.get("overflow") ?? 0}`,
    "# HELP envoy_cluster_upstream_rq_retry Retried upstream requests.",
    "# TYPE envoy_cluster_upstream_rq_retry counter",
    `envoy_cluster_upstream_rq_retry{cluster_name="${CLUSTER}",service_name="${SERVICE}"} ${counters.get("retry") ?? 0}`,
    "# HELP envoy_cluster_upstream_cx_active Open connections to the upstream.",
    "# TYPE envoy_cluster_upstream_cx_active gauge",
    `envoy_cluster_upstream_cx_active{cluster_name="${CLUSTER}",service_name="${SERVICE}"} ${pool.active}`,
  ];
  return lines.join("\n") + "\n";
}

/* ---------------- Ledger and the connection pool in front of it ---------------- */

const pool = { active: 0, queue: [] };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const jitter = (mean) => Math.max(5, mean * (0.6 + Math.random() * 0.8));

/** One upstream attempt through the pool. Resolves { code, flag, ms }. */
async function callLedger() {
  const started = Date.now();
  if (pool.active >= config.maxConnections) {
    if (pool.queue.length >= config.http1MaxPendingRequests) {
      counters.set("overflow", (counters.get("overflow") ?? 0) + 1);
      return { code: 503, flag: "UO", ms: Date.now() - started };
    }
    await new Promise((release) => pool.queue.push(release));
  }
  pool.active += 1;
  try {
    await sleep(jitter(config.ledgerLatencyMs));
    const failed = Math.random() < config.ledgerErrorRate;
    return { code: failed ? 503 : 200, flag: "-", ms: Date.now() - started };
  } finally {
    pool.active -= 1;
    pool.queue.shift()?.();
  }
}

/* ---------------- Telemetry export (OTLP JSON to the Collector) ---------------- */

const outbox = { logs: [], spans: [] };
const exportStats = { sent: 0, failed: 0, skipped: 0 };
let logBudget = 0;
setInterval(() => { logBudget = Math.min(logBudget + LOGS_PER_SECOND, Math.max(1, LOGS_PER_SECOND * 2)); }, 1000).unref();

const attr = (key, value) => (typeof value === "number" ? { key, value: { intValue: String(value) } } : { key, value: { stringValue: String(value) } });
const nanos = (ms) => `${BigInt(Math.round(ms)) * 1000000n}`;

function recordFailure({ startedMs, endMs, attempts, final, payment }) {
  if (logBudget < 1) return;
  logBudget -= 1;
  const traceId = randomBytes(16).toString("hex");
  const serverId = randomBytes(8).toString("hex");
  const message =
    final.flag === "UO"
      ? `{"lib":"envoy-proxy","msg":"upstream connect error or disconnect/reset before headers. reset reason: overflow","upstream":"${UPSTREAM}","code":503}`
      : final.flag === "URX"
        ? `{"lib":"envoy-proxy","msg":"retry exhausted","attempts":${attempts},"upstream":"${UPSTREAM}","code":503}`
        : `{"lib":"envoy-proxy","msg":"upstream returned 503","upstream":"${UPSTREAM}","code":503}`;
  outbox.logs.push({
    timeUnixNano: nanos(endMs), observedTimeUnixNano: nanos(endMs), severityNumber: 13, severityText: "WARN",
    traceId, spanId: serverId, body: { stringValue: message },
    attributes: [attr("response_flags", final.flag), attr("upstream_cluster", CLUSTER), attr("http.route", "/v1/payments/charge"), attr("merchant", payment.merchant?.id ?? String(payment.merchant)), attr("payment.method", String(payment.method ?? "unknown"))],
  });
  outbox.spans.push({
    traceId, spanId: serverId, name: "POST /v1/payments/charge", kind: 2,
    startTimeUnixNano: nanos(startedMs), endTimeUnixNano: nanos(endMs), status: { code: 2 },
    attributes: [attr("http.route", "/v1/payments/charge"), attr("http.response.status_code", 503)],
  });
  outbox.spans.push({
    traceId, spanId: randomBytes(8).toString("hex"), parentSpanId: serverId, name: `ledger ${UPSTREAM}`, kind: 3,
    startTimeUnixNano: nanos(startedMs + 1), endTimeUnixNano: nanos(endMs), status: { code: 2 },
    attributes: [attr("server.address", UPSTREAM), attr("http.response.status_code", 503), attr("response_flags", final.flag), attr("retry_count", attempts - 1)],
  });
}

async function flush() {
  const logs = outbox.logs.splice(0);
  const spans = outbox.spans.splice(0);
  if (!logs.length && !spans.length) return;
  if (!OTLP) {
    exportStats.skipped += logs.length;
    return;
  }
  const resource = { attributes: [attr("service.name", SERVICE)] };
  const scope = { name: "cha-bagan-simulator" };
  const post = (signal, body) =>
    fetch(`${OTLP}/v1/${signal}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal: AbortSignal.timeout(3000) })
      .then((r) => { if (!r.ok) throw new Error(String(r.status)); });
  try {
    await Promise.all([
      spans.length ? post("traces", { resourceSpans: [{ resource, scopeSpans: [{ scope, spans }] }] }) : null,
      logs.length ? post("logs", { resourceLogs: [{ resource, scopeLogs: [{ scope, logRecords: logs }] }] }) : null,
    ]);
    exportStats.sent += logs.length;
  } catch {
    exportStats.failed += logs.length;
  }
}
setInterval(flush, 1000).unref();

/* ---------------- Payments ---------------- */

const seconds = []; // per-second outcome counts for the control page: { t, ok, failed }
const bucketNow = () => {
  const t = Math.floor(Date.now() / 1000);
  let b = seconds[seconds.length - 1];
  if (!b || b.t !== t) {
    b = { t, ok: 0, failed: 0, declined: 0, overflow: 0, ms: [] };
    seconds.push(b);
    if (seconds.length > 120) seconds.shift();
  }
  return b;
};

async function charge(payment) {
  const started = Date.now();
  let attempt = 0;
  let result;
  for (;;) {
    attempt += 1;
    result = await callLedger();
    inc("istio_requests_total", { reporter: "source", source_workload: SERVICE, destination_service: UPSTREAM, response_code: result.code, response_flags: result.flag });
    if (result.code === 200 || attempt > config.retryAttempts) break;
    counters.set("retry", (counters.get("retry") ?? 0) + 1);
    await sleep(25 * attempt);
  }
  let final = result.code !== 200 && attempt > 1 ? { ...result, flag: "URX" } : result;
  const decline = final.code === 200 ? maybeDecline(payment) : null;
  if (decline) final = { ...final, code: 402, decline };
  const ms = Date.now() - started + 3;
  inc("istio_requests_total", { reporter: "destination", destination_service: SERVICE, source_workload: "gateway-edge", response_code: final.code, response_flags: "-" });
  observe(ms);
  const b = bucketNow();
  b.ms.push(ms);
  if (final.code === 200) b.ok += 1;
  else if (final.code === 402) b.declined += 1;
  else {
    b.failed += 1;
    if (result.flag === "UO") b.overflow += 1;
    recordFailure({ startedMs: started, endMs: Date.now(), attempts: attempt, final, payment });
  }
  return { final, attempts: attempt, ms };
}

const recent = []; // newest last, for the live stream on the control page
const REASON = { UO: "upstream_overflow", URX: "retries_exhausted", "-": "upstream_error" };

/** Run one payment end to end and describe the outcome the way the API answers it. */
async function processPayment(input, source) {
  const payment = { ...randomPayment(), ...input };
  const at = Date.now();
  const traceId = randomBytes(16).toString("hex");
  const { final, attempts, ms } = await charge(payment);
  const id = `pay_${randomBytes(8).toString("hex")}`;
  const status = final.code === 200 ? "succeeded" : final.code === 402 ? "declined" : "failed";
  const reason = status === "declined" ? final.decline : status === "failed" ? REASON[final.flag] ?? "upstream_error" : null;
  const body = { payment_id: id, status, reason, http_status: final.code, attempts, latency_ms: ms, trace_id: traceId, request: payment };
  recent.push({ at: iso(at), source, ...body });
  if (recent.length > 60) recent.shift();
  return body;
}

/* ---------------- Built-in traffic generator (control page) ---------------- */

const generator = { running: false, rps: 100, sent: 0, startedAt: null, timer: null, next: 0 };
function startGenerator(rps) {
  generator.rps = Math.max(1, Math.min(400, Math.round(rps)));
  if (generator.running) return;
  generator.running = true;
  generator.startedAt = Date.now();
  generator.next = performance.now();
  generator.timer = setInterval(() => {
    const now = performance.now();
    while (generator.next <= now) {
      generator.sent += 1;
      processPayment({}, "generator").catch(() => {});
      generator.next += (-Math.log(1 - Math.random()) * 1000) / generator.rps;
    }
  }, 5);
}
function stopGenerator() {
  clearInterval(generator.timer);
  generator.running = false;
  generator.timer = null;
}

/* ---------------- Backend link (read-only status, polled server-side) ---------------- */

const backend = { origin: BACKEND, console: CONSOLE_URL, reachable: false, checked_at: null, instance: null, ports: null, error: null };
async function pollBackend() {
  try {
    const r = await fetch(`${BACKEND}/status`, { signal: AbortSignal.timeout(2000) });
    const body = await r.json().catch(() => ({}));
    Object.assign(backend, { reachable: r.ok, instance: body.instance ?? null, ports: body.ports ?? null, error: r.ok ? null : `HTTP ${r.status}` });
  } catch (e) {
    Object.assign(backend, { reachable: false, instance: null, ports: null, error: e?.name === "TimeoutError" ? "timeout" : "unreachable" });
  }
  backend.checked_at = iso(Date.now());
}
pollBackend();
setInterval(pollBackend, 5000).unref();

/* ---------------- Change events (Git commit, then GitOps sync) ---------------- */

const SOURCES = ["git", "gitops", "k8s_audit", "feature_flag"];
mkdirSync(CHANGE_DIR, { recursive: true });
for (const s of SOURCES) if (!existsSync(join(CHANGE_DIR, `${s}.jsonl`))) writeFileSync(join(CHANGE_DIR, `${s}.jsonl`), "");
let changeSeq = 0;
const iso = (ms) => new Date(ms).toISOString().replace("Z", "+00:00");

/** Commit a change now; GitOps applies it after SIM_SYNC_DELAY_MS. */
function commitChange(knob, value, { author = "platform.engineer@kolapata.example", message } = {}) {
  const spec = KNOBS[knob];
  const previous = pendingChanges.filter((c) => c.knob === knob).at(-1)?.value ?? config[knob];
  if (String(previous) === String(value)) return { unchanged: true, knob, value };
  changeSeq += 1;
  const id = `SIM-${Date.now().toString(36)}-${changeSeq}`;
  const sha = randomBytes(4).toString("hex").slice(0, 7);
  const committedAt = Date.now();
  const syncedAt = committedAt + SYNC_DELAY_MS;
  const attributes = {
    object_kind: spec.kind, object_name: spec.name, field: spec.field,
    previous_value: String(previous), current_value: String(value),
    author, commit_sha: sha, message: message ?? `set ${spec.field.split(".").pop()} to ${value}`,
    repository: spec.path ? "infra/mesh" : "infra/simulated", path: spec.path ?? "",
  };
  // Workload knobs (simulated ledger behaviour) are not configuration in Git: record them as a deploy only.
  if (spec.path) appendFileSync(join(CHANGE_DIR, "git.jsonl"), JSON.stringify({ id, at: iso(committedAt), attributes }) + "\n");
  const change = { id, knob, value, sha, committedAt, syncedAt };
  const entry = { id, field: spec.field, object: `${spec.kind}/${spec.name}`, previous: String(previous), value: String(value), commit_sha: sha, committed_at: iso(committedAt), applied_at: null };
  changeLog.push(entry);
  if (changeLog.length > 20) changeLog.shift();
  pendingChanges.push(change);
  setTimeout(() => {
    config[knob] = value;
    entry.applied_at = iso(syncedAt);
    pendingChanges.splice(pendingChanges.indexOf(change), 1);
    appendFileSync(
      join(CHANGE_DIR, spec.path ? "gitops.jsonl" : "k8s_audit.jsonl"),
      JSON.stringify({ id: `${id}-sync`, at: iso(syncedAt), attributes: { ...attributes, revision: `main@${sha}`, synced_at: iso(syncedAt), verb: spec.path ? "apply" : "patch" } }) + "\n",
    );
    console.log(`[sim] applied ${spec.field} ${previous} → ${value} (${id})`);
  }, SYNC_DELAY_MS);
  console.log(`[sim] committed ${spec.field} ${previous} → ${value} (${id}); applies in ${SYNC_DELAY_MS / 1000}s`);
  return { id, knob, field: spec.field, previous, value, commit_sha: sha, committed_at: iso(committedAt), applies_at: iso(syncedAt) };
}

/* ---------------- HTTP ---------------- */

const json = (res, status, body) => {
  res.writeHead(status, { "content-type": "application/json", "cache-control": "no-store" });
  res.end(JSON.stringify(body));
};
const readBody = (req) =>
  new Promise((ok) => {
    let raw = "";
    req.on("data", (c) => { raw += c; if (raw.length > 65536) req.destroy(); });
    req.on("end", () => { try { ok(raw ? JSON.parse(raw) : {}); } catch { ok(null); } });
  });

const p95 = (list) => { if (!list.length) return null; const s = list.slice().sort((a, b) => a - b); return s[Math.min(s.length - 1, Math.floor(s.length * 0.95))]; };
function state() {
  const window = seconds.slice(-61, -1); // last 60 complete seconds
  const ok = window.reduce((n, b) => n + b.ok, 0);
  const failed = window.reduce((n, b) => n + b.failed, 0);
  const declined = window.reduce((n, b) => n + b.declined, 0);
  const last5 = window.slice(-5);
  const total = ok + failed + declined;
  return {
    service: SERVICE,
    config,
    pending: pendingChanges.map(({ id, knob, value, syncedAt }) => ({ id, knob, value, applies_at: iso(syncedAt) })),
    pool: { active: pool.active, queued: pool.queue.length },
    initial: Object.fromEntries(Object.entries(KNOBS).map(([k, v]) => [k, v.initial])),
    last_60s: { ok, failed, declined, total, failure_rate: total ? failed / total : null, decline_rate: total ? declined / total : null },
    throughput: last5.length ? last5.reduce((n, b) => n + b.ok + b.failed + b.declined, 0) / last5.length : 0,
    p95_ms: p95(window.slice(-10).flatMap((b) => b.ms)),
    per_second: window.map(({ t, ok, failed, declined, ms }) => ({ t, ok, failed, declined, p95: p95(ms) })),
    recent: recent.slice(-40).reverse(),
    generator: { running: generator.running, rps: generator.rps, sent: generator.sent },
    backend,
    sync_delay_ms: SYNC_DELAY_MS,
    changes: changeLog.slice().reverse(),
    telemetry: { otlp: OTLP || null, ...exportStats },
    change_dir: CHANGE_DIR,
  };
}

const PRESETS = {
  "pool-cap": [["maxConnections", 20], ["http1MaxPendingRequests", 10]],
  retries: [["retryAttempts", 2]],
  "ledger-errors": [["ledgerErrorRate", 0.3]],
  "ledger-slow": [["ledgerLatencyMs", 600]],
  restore: Object.entries(KNOBS).map(([k, v]) => [k, v.initial]),
};

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", "http://sim");
  const path = url.pathname;
  try {
    if (req.method === "POST" && path === "/v1/payments/charge") {
      const body = (await readBody(req)) ?? {};
      const out = await processPayment(body && typeof body === "object" && !Array.isArray(body) ? body : {}, "api");
      return json(res, out.http_status, out);
    }
    if (req.method === "POST" && path === "/payments/random") {
      const body = (await readBody(req)) ?? {};
      const count = Math.max(1, Math.min(500, Number(body.count) || 1));
      if (count === 1) return json(res, 200, await processPayment({}, "manual"));
      const all = await Promise.all(Array.from({ length: count }, () => processPayment({}, "burst")));
      const tally = all.reduce((t, p) => ({ ...t, [p.status]: (t[p.status] ?? 0) + 1 }), {});
      return json(res, 200, { count, ...tally });
    }
    if (req.method === "POST" && path === "/traffic") {
      const body = (await readBody(req)) ?? {};
      if (body.running === false) stopGenerator();
      else if (body.rps !== undefined || body.running === true) {
        const rps = Number(body.rps ?? generator.rps);
        if (!Number.isFinite(rps) || rps <= 0) return json(res, 400, { error: "invalid-rps" });
        if (generator.running) generator.rps = Math.max(1, Math.min(400, Math.round(rps)));
        else if (body.running === true) startGenerator(rps);
        else generator.rps = Math.max(1, Math.min(400, Math.round(rps)));
      }
      return json(res, 200, { running: generator.running, rps: generator.rps, sent: generator.sent });
    }
    if (req.method === "GET" && path === "/metrics") {
      res.writeHead(200, { "content-type": "text/plain; version=0.0.4" });
      return res.end(metricsText());
    }
    if (req.method === "GET" && path === "/state") return json(res, 200, state());
    if (req.method === "GET" && path === "/healthz") return json(res, 200, { status: "ok" });
    if (req.method === "POST" && path === "/faults") {
      const body = await readBody(req);
      if (!body) return json(res, 400, { error: "invalid-json" });
      const steps = body.preset ? PRESETS[body.preset] : body.knob ? [[body.knob, body.value]] : null;
      if (!steps) return json(res, 400, { error: "unknown-fault", presets: Object.keys(PRESETS), knobs: Object.keys(KNOBS) });
      for (const [k, v] of steps) {
        if (!(k in KNOBS) || typeof v !== "number" || !Number.isFinite(v) || v < 0 || (k === "ledgerErrorRate" && v > 1)) {
          return json(res, 400, { error: "invalid-value", knob: k, value: v });
        }
      }
      return json(res, 202, { changes: steps.map(([k, v]) => commitChange(k, v, { author: body.author, message: body.message })) });
    }
    if (req.method === "GET" && (path === "/" || path === "/control")) {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
      return res.end(readFileSync(join(HERE, "control.html")));
    }
    json(res, 404, { error: "not-found" });
  } catch (e) {
    json(res, 500, { error: "internal", detail: String(e?.message ?? e) });
  }
});
server.keepAliveTimeout = 30000;
server.listen(PORT, BIND, () => {
  console.log(`[sim] payments-api on http://${BIND}:${PORT}  (control page /, metrics /metrics, state /state)`);
  console.log(`[sim] OTLP export: ${OTLP || "off (set OTEL_EXPORTER_OTLP_ENDPOINT)"} · change feed: ${CHANGE_DIR}`);
});
