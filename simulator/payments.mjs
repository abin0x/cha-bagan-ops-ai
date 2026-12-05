// Synthetic payments-api for live checks. No real money, cards or gateways: every payment is simulated.
//
// It models the path the backend watches:
//
//   gateway-edge → payments-api sidecar (local rate limit) → payments-api pods (stable, canary)
//                → Envoy connection pool → ledger-service pods (capacity, readiness, crash loops)
//
// What comes out is what a real mesh would emit: Istio/Envoy and kube-state metrics on /metrics,
// OTLP logs and traces for a budgeted sample of failures, and Git, GitOps, Kubernetes-audit and
// feature-flag change events (JSONL) in the format the backend's live change feed reads.
//
//   node simulator/payments.mjs            → http://127.0.0.1:18080  (control page at /)
//
// Environment:
//   SIM_PORT=18080  SIM_BIND=127.0.0.1
//   OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318   (unset: no logs or traces are exported)
//   SIM_CHANGE_DIR=simulator/changes                      (git, gitops, k8s_audit, feature_flag .jsonl)
//   SIM_SYNC_DELAY_MS=5000                                (GitOps applies a commit after this delay)
//   SIM_LOGS_PER_HOUR=180                                 (failure logs exported per hour; the backend reads ≤250 per window)
//   SIM_BACKEND_ORIGIN=http://127.0.0.1:8080              (backend whose /status the page shows)
//   SIM_CONSOLE_URL=http://localhost:3000/incidents

import { createServer } from "node:http";
import { randomBytes } from "node:crypto";
import { appendFileSync, mkdirSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { randomPayment, maybeDecline } from "./random-payment.mjs";
import { SCENARIOS, DISTRACTORS } from "./scenarios.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.SIM_PORT ?? 18080);
const BIND = process.env.SIM_BIND ?? "127.0.0.1";
const OTLP = (process.env.OTEL_EXPORTER_OTLP_ENDPOINT ?? "").replace(/\/$/, "");
const CHANGE_DIR = resolve(process.env.SIM_CHANGE_DIR ?? join(HERE, "changes"));
const SYNC_DELAY_MS = Number(process.env.SIM_SYNC_DELAY_MS ?? 5000);
const LOGS_PER_HOUR = Number(process.env.SIM_LOGS_PER_HOUR ?? 180);
const BACKEND = (process.env.SIM_BACKEND_ORIGIN ?? "http://127.0.0.1:8080").replace(/\/$/, "");
const CONSOLE_URL = process.env.SIM_CONSOLE_URL ?? "http://localhost:3000/incidents";

const SERVICE = "payments-api";
const UPSTREAM = "ledger-service";
const NAMESPACE = "payments";
const CLUSTER = `outbound|8080||${UPSTREAM}.${NAMESPACE}.svc.cluster.local`;
const BUCKETS = [5, 10, 25, 50, 100, 200, 300, 500, 1000, 2500, 5000];
const LEDGER_CAPACITY = 90; // concurrent calls three ready ledger pods absorb before they slow down
const NOISE_ERROR_RATE = 0.0003; // background ledger errors on a healthy day
const STABLE_VERSION = "2.13.4";
const BUGGY_IMAGES = { "payments-api:2.14.0": 0.45 }; // share of requests the buggy build fails

const now = () => Date.now();
const iso = (ms) => new Date(ms).toISOString().replace("Z", "+00:00");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const jitter = (mean) => Math.max(2, mean * (0.6 + Math.random() * 0.8));
const gauss = () => Math.sqrt(-2 * Math.log(1 - Math.random())) * Math.cos(2 * Math.PI * Math.random());
/** Long-tailed service time around a median, like real latency (p95 ≈ 1.5 × median). */
const serviceTime = (median) => Math.max(5, median * Math.exp(0.25 * gauss()));
const hex = (n) => randomBytes(n).toString("hex");
const suffix = () => Array.from(randomBytes(5), (b) => "bcdfghjklmnpqrstvwxz2456789"[b % 27]).join("");
const pick = (list) => list[Math.floor(Math.random() * list.length)];

/* ---------------- Configuration: what a change can touch ---------------- */

// via: git (commit, then GitOps sync), audit (applied by a controller or kubectl, k8s audit log),
// none (behaviour of a dependency: no change event exists, like in real life).
const KNOBS = {
  maxConnections: { via: "git", kind: "DestinationRule", name: UPSTREAM, field: "trafficPolicy.connectionPool.tcp.maxConnections", path: "destinationrules/ledger-service.yaml", initial: 200 },
  http1MaxPendingRequests: { via: "git", kind: "DestinationRule", name: UPSTREAM, field: "trafficPolicy.connectionPool.http.http1MaxPendingRequests", path: "destinationrules/ledger-service.yaml", initial: 1024 },
  retryAttempts: { via: "git", kind: "VirtualService", name: "payments-to-ledger", field: "http[0].retries.attempts", path: "virtualservices/payments-to-ledger.yaml", initial: 0 },
  canaryImage: { via: "git", kind: "Deployment", name: "payments-api-canary", field: "spec.template.spec.containers[0].image", path: "apps/payments-api/canary.yaml", initial: `payments-api:${STABLE_VERSION}`, type: "string" },
  canaryWeight: { via: "audit", kind: "VirtualService", name: SERVICE, field: "http[0].route[1].weight", path: "virtualservices/payments-api.yaml", initial: 0 },
  rateLimitTokens: { via: "git", kind: "EnvoyFilter", name: "payments-api-local-ratelimit", field: "spec.configPatches[0].patch.value.typed_config.token_bucket.max_tokens", path: "envoyfilters/payments-api-ratelimit.yaml", initial: 1000 },
  ledgerMemory: { via: "git", kind: "Deployment", name: UPSTREAM, field: "spec.template.spec.containers[0].resources.limits.memory", path: "apps/ledger-service/deployment.yaml", initial: "512Mi", type: "string" },
  ledgerErrorRate: { via: "none", initial: 0, max: 1 },
  ledgerLatencyMs: { via: "none", initial: 150 },
};
const INITIAL = Object.fromEntries(Object.entries(KNOBS).map(([k, v]) => [k, v.initial]));
const config = { ...INITIAL };

/* ---------------- Workloads ---------------- */

const stableRs = `payments-api-${hex(4).slice(0, 9)}`;
const stablePods = Array.from({ length: 3 }, () => `${stableRs}-${suffix()}`);
let canaryPod = `payments-api-canary-${hex(4).slice(0, 9)}-${suffix()}`;

let ledgerRs = `ledger-service-${hex(4).slice(0, 9)}`;
const ledgerPods = Array.from({ length: 3 }, () => ({ name: `${ledgerRs}-${suffix()}`, state: "running", ready: true, restarts: 0, until: 0, oomAt: 0, reason: null }));
const memoryMi = () => parseInt(String(config.ledgerMemory), 10) || 512;
const oomDelay = () => 6_000 + Math.random() * 9_000; // under load, a 128Mi heap fills in seconds

/** Rolling restart onto the current memory limit (a new ReplicaSet), one pod every 8 s. */
function rollLedger() {
  ledgerRs = `ledger-service-${hex(4).slice(0, 9)}`;
  ledgerPods.forEach((pod, i) => setTimeout(() => {
    Object.assign(pod, { name: `${ledgerRs}-${suffix()}`, state: "starting", ready: false, restarts: 0, until: now() + 3000, oomAt: 0, reason: "ContainerCreating", lastTermination: null });
  }, i * 8000));
}
setInterval(() => {
  const t = now();
  for (const pod of ledgerPods) {
    if (pod.state === "starting" && t >= pod.until) {
      Object.assign(pod, { state: "running", ready: true, reason: null, oomAt: memoryMi() < 256 ? t + oomDelay() : 0 });
    } else if (pod.state === "running" && pod.oomAt && t >= pod.oomAt) {
      pod.restarts += 1;
      const backoff = Math.min(60_000, 10_000 * 2 ** (pod.restarts - 1));
      Object.assign(pod, { state: "crashloop", ready: false, reason: "CrashLoopBackOff", until: t + backoff, oomAt: 0, lastTermination: "OOMKilled", generation: (pod.generation ?? 0) + 1 });
    } else if (pod.state === "crashloop" && t >= pod.until) {
      Object.assign(pod, { state: "starting", until: t + 2500, reason: "ContainerCreating" });
    } else if (pod.state === "running" && !pod.oomAt && memoryMi() < 256) {
      pod.oomAt = t + oomDelay();
    } else if (pod.state === "running" && pod.oomAt && memoryMi() >= 256) {
      pod.oomAt = 0;
    }
  }
}, 250).unref();
const readyLedger = () => ledgerPods.filter((p) => p.ready);

/* ---------------- Metrics ---------------- */

const counters = new Map();
const labelText = (labels) => Object.entries({ ...labels, service_name: SERVICE }).map(([k, v]) => `${k}="${v}"`).join(",");
const inc = (name, labels = {}, by = 1) => {
  const key = `${name}{${labelText(labels)}}`;
  counters.set(key, (counters.get(key) ?? 0) + by);
};
const latency = { buckets: BUCKETS.map(() => 0), inf: 0, sum: 0, count: 0 };
const observe = (ms) => {
  BUCKETS.forEach((b, i) => { if (ms <= b) latency.buckets[i] += 1; });
  latency.inf += 1;
  latency.sum += ms;
  latency.count += 1;
};
const CL = { cluster_name: CLUSTER };
const RL_LABELS = { envoy_http_conn_manager_prefix: "inbound_0.0.0.0_8080" };
// Counters that exist from the start, at zero, the way Envoy exports them.
for (const name of ["envoy_cluster_upstream_rq_pending_overflow", "envoy_cluster_upstream_cx_overflow", "envoy_cluster_upstream_rq_retry"]) inc(name, CL, 0);
inc("envoy_http_local_rate_limited", RL_LABELS, 0);

function metricsText() {
  const dest = labelText({ reporter: "destination", destination_service: SERVICE });
  const groups = new Map();
  for (const [key, value] of counters) {
    const name = key.slice(0, key.indexOf("{"));
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(`${key} ${value}`);
  }
  const lines = [];
  for (const [name, rows] of groups) lines.push(`# TYPE ${name} counter`, ...rows);
  lines.push(
    "# TYPE istio_request_duration_milliseconds histogram",
    ...BUCKETS.map((b, i) => `istio_request_duration_milliseconds_bucket{${dest},le="${b}"} ${latency.buckets[i]}`),
    `istio_request_duration_milliseconds_bucket{${dest},le="+Inf"} ${latency.inf}`,
    `istio_request_duration_milliseconds_sum{${dest}} ${latency.sum.toFixed(1)}`,
    `istio_request_duration_milliseconds_count{${dest}} ${latency.count}`,
    "# TYPE envoy_cluster_upstream_cx_active gauge",
    `envoy_cluster_upstream_cx_active{${labelText(CL)}} ${pool.active}`,
    "# TYPE kube_pod_status_ready gauge",
    ...ledgerPods.map((p) => `kube_pod_status_ready{${labelText({ namespace: NAMESPACE, pod: p.name, condition: "true" })}} ${p.ready ? 1 : 0}`),
    "# TYPE kube_pod_container_status_restarts_total counter",
    ...ledgerPods.map((p) => `kube_pod_container_status_restarts_total{${labelText({ namespace: NAMESPACE, pod: p.name, container: UPSTREAM })}} ${p.restarts}`),
    "# TYPE kube_deployment_status_replicas_ready gauge",
    `kube_deployment_status_replicas_ready{${labelText({ namespace: NAMESPACE, deployment: UPSTREAM })}} ${readyLedger().length}`,
    "# TYPE kube_deployment_spec_replicas gauge",
    `kube_deployment_spec_replicas{${labelText({ namespace: NAMESPACE, deployment: UPSTREAM })}} ${ledgerPods.length}`,
  );
  return lines.join("\n") + "\n";
}

/* ---------------- Inbound rate limit (payments-api sidecar) ---------------- */

const bucket = { tokens: config.rateLimitTokens, at: now() };
function takeToken() {
  const t = now();
  bucket.tokens = Math.min(config.rateLimitTokens, bucket.tokens + ((t - bucket.at) / 1000) * config.rateLimitTokens);
  bucket.at = t;
  if (bucket.tokens < 1) return false;
  bucket.tokens -= 1;
  return true;
}

/* ---------------- Ledger and the connection pool in front of it ---------------- */

const pool = { active: 0, queue: [] };

/** One upstream attempt through the pool. Resolves { code, flag, ms, pod, upstreamError }. */
async function callLedger() {
  const started = now();
  if (!readyLedger().length) return { code: 503, flag: "UH", ms: 0 };
  if (pool.active >= config.maxConnections) {
    inc("envoy_cluster_upstream_cx_overflow", CL);
    if (pool.queue.length >= config.http1MaxPendingRequests) {
      inc("envoy_cluster_upstream_rq_pending_overflow", CL);
      return { code: 503, flag: "UO", ms: now() - started };
    }
    await new Promise((release) => pool.queue.push(release));
  }
  pool.active += 1;
  try {
    const ready = readyLedger();
    if (!ready.length) return { code: 503, flag: "UH", ms: now() - started };
    const pod = pick(ready);
    const generation = pod.generation ?? 0;
    const capacity = (LEDGER_CAPACITY * ready.length) / ledgerPods.length;
    const load = pool.active / capacity;
    // An overloaded ledger slows down (queueing) and then starts shedding work with 503s.
    await sleep(serviceTime(config.ledgerLatencyMs * (1 + Math.min(2, Math.max(0, load - 0.7) * 2.5))));
    // The pod was killed while it held this request: the connection is reset (503 UC).
    if ((pod.generation ?? 0) !== generation || !pod.ready) return { code: 503, flag: "UC", ms: now() - started, pod: pod.name };
    const overload = Math.min(0.5, Math.max(0, load - 1) * 0.5);
    const failed = Math.random() < Math.min(0.97, config.ledgerErrorRate + overload + NOISE_ERROR_RATE);
    return { code: failed ? 503 : 200, flag: "-", ms: now() - started, pod: pod.name, upstreamError: failed };
  } finally {
    pool.active -= 1;
    pool.queue.shift()?.();
  }
}

/* ---------------- Telemetry export (OTLP JSON to the Collector) ---------------- */

const outbox = { logs: [], spans: [] };
const exportStats = { sent: 0, failed: 0, skipped: 0 };
let logBudget = 15;
setInterval(() => { logBudget = Math.min(15, logBudget + LOGS_PER_HOUR / 3600); }, 1000).unref();

const attr = (key, value) => (typeof value === "number" ? { key, value: { intValue: String(value) } } : { key, value: { stringValue: String(value) } });
const nanos = (ms) => `${BigInt(Math.round(ms)) * 1000000n}`;

const MESSAGES = {
  UO: () => `upstream connect error or disconnect/reset before headers. reset reason: overflow (upstream ${UPSTREAM})`,
  UH: () => `no healthy upstream for ${CLUSTER}`,
  URX: (o) => `upstream request retries exhausted after ${o.attempts} attempts; upstream returned 503 (${UPSTREAM})`,
  "-": () => `upstream returned 503 from ${UPSTREAM}`,
  UC: () => `upstream connect error or disconnect/reset before headers. reset reason: connection termination (upstream ${UPSTREAM})`,
  RL: () => "local_rate_limited: request rejected by payments-api local rate limit",
  BUG: () => "canary payments-api 2.14.0: fee calculation failed: merchant tier missing (track=canary)",
};

function exportFailure(o) {
  if (logBudget < 1) { exportStats.skipped += 1; return; }
  logBudget -= 1;
  const message = (MESSAGES[o.bug ? "BUG" : o.flag] ?? MESSAGES["-"])(o);
  const flag = o.bug ? "-" : o.flag;
  const track = o.canary ? "canary" : "stable";
  const serverId = hex(8);
  outbox.logs.push({
    timeUnixNano: nanos(o.end), observedTimeUnixNano: nanos(o.end), severityNumber: 17, severityText: "ERROR",
    traceId: o.traceId, spanId: serverId, body: { stringValue: message },
    attributes: [attr("response_flags", flag), attr("http.route", "/v1/payments/charge"), attr("http.response.status_code", o.code), attr("k8s.pod.name", o.pod), attr("deployment.track", track), attr("upstream_cluster", CLUSTER)],
  });
  outbox.spans.push({ service: SERVICE, span: {
    traceId: o.traceId, spanId: serverId, name: "POST /v1/payments/charge", kind: 2,
    startTimeUnixNano: nanos(o.start), endTimeUnixNano: nanos(o.end), status: { code: 2, message },
    attributes: [attr("http.route", "/v1/payments/charge"), attr("http.response.status_code", o.code), attr("response_flags", flag), attr("k8s.pod.name", o.pod), attr("deployment.track", track), attr("service.version", o.version)],
  } });
  if (o.bug || o.flag === "RL") return;
  const clientId = hex(8);
  outbox.spans.push({ service: SERVICE, span: {
    traceId: o.traceId, spanId: clientId, parentSpanId: serverId, name: `POST ${UPSTREAM}/v1/entries`, kind: 3,
    startTimeUnixNano: nanos(o.start + 2), endTimeUnixNano: nanos(Math.max(o.start + 3, o.end - 1)), status: { code: 2 },
    attributes: [attr("server.address", UPSTREAM), attr("http.response.status_code", 503), attr("response_flags", o.flag), attr("retry_count", Math.max(0, o.attempts - 1))],
  } });
  if (o.upstreamError) {
    outbox.spans.push({ service: UPSTREAM, span: {
      traceId: o.traceId, spanId: hex(8), parentSpanId: clientId, name: "POST /v1/entries", kind: 2,
      startTimeUnixNano: nanos(o.start + 3), endTimeUnixNano: nanos(Math.max(o.start + 4, o.end - 2)), status: { code: 2, message: "database unavailable" },
      attributes: [attr("http.response.status_code", 503), attr("k8s.pod.name", o.ledgerPod ?? "")],
    } });
  }
}

async function flush() {
  const logs = outbox.logs.splice(0);
  const spans = outbox.spans.splice(0);
  if ((!logs.length && !spans.length) || !OTLP) return;
  const scope = { name: "cha-bagan-simulator" };
  const resource = (service) => ({ attributes: [attr("service.name", service), attr("k8s.namespace.name", NAMESPACE)] });
  const byService = new Map();
  for (const { service, span } of spans) {
    if (!byService.has(service)) byService.set(service, []);
    byService.get(service).push(span);
  }
  const post = (signal, body) =>
    fetch(`${OTLP}/v1/${signal}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal: AbortSignal.timeout(3000) })
      .then((r) => { if (!r.ok) throw new Error(String(r.status)); });
  try {
    await Promise.all([
      spans.length ? post("traces", { resourceSpans: [...byService].map(([service, list]) => ({ resource: resource(service), scopeSpans: [{ scope, spans: list }] })) }) : null,
      logs.length ? post("logs", { resourceLogs: [{ resource: resource(SERVICE), scopeLogs: [{ scope, logRecords: logs }] }] }) : null,
    ]);
    exportStats.sent += logs.length;
  } catch {
    exportStats.failed += logs.length;
  }
}
setInterval(flush, 1000).unref();

/* ---------------- Payments ---------------- */

const seconds = []; // per-second outcomes
const bucketNow = () => {
  const t = Math.floor(now() / 1000);
  let b = seconds[seconds.length - 1];
  if (!b || b.t !== t) {
    b = { t, ok: 0, failed: 0, limited: 0, declined: 0, ms: [], flags: {}, retries: 0 };
    seconds.push(b);
    if (seconds.length > 600) seconds.shift();
  }
  return b;
};
const recent = [];
const REASON = { UO: "upstream_overflow", UH: "no_healthy_upstream", UC: "upstream_reset", URX: "retries_exhausted", "-": "upstream_error", RL: "rate_limited" };

async function processPayment(input, source) {
  const payment = { ...randomPayment(), ...input };
  const start = now();
  const traceId = hex(16);
  let o;
  if (!takeToken()) {
    inc("envoy_http_local_rate_limited", RL_LABELS);
    o = { code: 429, flag: "RL", attempts: 0, pod: pick(stablePods), canary: false, version: STABLE_VERSION };
  } else {
    const canary = config.canaryWeight > 0 && Math.random() * 100 < config.canaryWeight;
    const version = canary ? String(config.canaryImage).split(":")[1] : STABLE_VERSION;
    const pod = canary ? canaryPod : pick(stablePods);
    await sleep(jitter(4));
    if (canary && Math.random() < (BUGGY_IMAGES[config.canaryImage] ?? 0)) {
      o = { code: 500, flag: "-", attempts: 0, pod, canary, version, bug: true };
    } else {
      let attempt = 0, r;
      for (;;) {
        attempt += 1;
        r = await callLedger();
        inc("istio_requests_total", { reporter: "source", source_workload: SERVICE, destination_service: UPSTREAM, response_code: r.code, response_flags: r.flag });
        if (r.code === 200 || attempt > config.retryAttempts) break;
        inc("envoy_cluster_upstream_rq_retry", CL);
        bucketNow().retries += 1;
        await sleep(25 * attempt);
      }
      const flag = r.code !== 200 && attempt > 1 ? "URX" : r.flag;
      o = { code: r.code, flag, attempts: attempt, pod, canary, version, upstreamError: r.upstreamError, ledgerPod: r.pod };
    }
  }
  const decline = o.code === 200 ? maybeDecline(payment) : null;
  if (decline) o = { ...o, code: 402, decline };
  const end = now();
  const ms = end - start + 2;
  inc("istio_requests_total", {
    reporter: "destination", destination_service: SERVICE, destination_workload: o.canary ? "payments-api-canary" : SERVICE,
    destination_version: o.version, pod: o.pod, source_workload: "gateway-edge",
    response_code: o.code, response_flags: o.flag === "RL" ? "RL" : "-",
  });
  observe(ms);
  const b = bucketNow();
  b.ms.push(ms);
  if (o.code === 200) b.ok += 1;
  else if (o.code === 402) b.declined += 1;
  else if (o.code === 429) b.limited += 1;
  else b.failed += 1;
  if (o.code >= 429 && o.code !== 402) {
    const key = o.bug ? "500" : o.flag === "-" ? "503" : o.flag;
    b.flags[key] = (b.flags[key] ?? 0) + 1;
    exportFailure({ ...o, start, end, traceId });
  }

  const status = o.code === 200 ? "succeeded" : o.code === 402 ? "declined" : o.code === 429 ? "rejected" : "failed";
  const reason = o.decline ?? (o.bug ? "internal_error" : o.code === 200 ? null : REASON[o.flag] ?? "upstream_error");
  const body = {
    payment_id: `pay_${hex(8)}`, status, reason, http_status: o.code, attempts: o.attempts, latency_ms: ms, trace_id: traceId,
    served_by: { pod: o.pod, version: o.version, track: o.canary ? "canary" : "stable" }, request: payment,
  };
  recent.push({ at: iso(start), source, ...body });
  if (recent.length > 60) recent.shift();
  return body;
}

/* ---------------- Traffic generator ---------------- */

const generator = { running: false, rps: 100, profile: "steady", sent: 0, timer: null, next: 0, spikes: [], noise: 1, startedAt: now() };
function currentRate(t = now()) {
  let r = generator.rps;
  if (generator.profile === "realistic") {
    const cycle = ((t - generator.startedAt) / 600_000) * 2 * Math.PI; // a compressed day: 10 minutes
    r *= (1 + 0.22 * Math.sin(cycle) + 0.06 * Math.sin(cycle * 7.3)) * generator.noise;
  }
  for (const s of generator.spikes) if (t >= s.from && t < s.to) r *= s.factor;
  return Math.max(0.5, r);
}
setInterval(() => {
  generator.noise += (1 - generator.noise) * 0.2 + (Math.random() - 0.5) * 0.08;
  generator.spikes = generator.spikes.filter((s) => s.to > now());
  if (generator.running && generator.profile === "realistic" && !generator.spikes.length && Math.random() < 1 / 150) {
    addSpike(1.5 + Math.random() * 0.6, 15_000 + Math.random() * 20_000, "flash sale");
  }
}, 1000).unref();
function addSpike(factor, ms, label) {
  const from = now();
  generator.spikes.push({ factor, from, to: from + ms, label });
}
function startGenerator() {
  if (generator.running) return;
  generator.running = true;
  generator.next = performance.now();
  generator.timer = setInterval(() => {
    const t = performance.now();
    while (generator.next <= t) {
      generator.sent += 1;
      processPayment({}, "generator").catch(() => {});
      generator.next += (-Math.log(1 - Math.random()) * 1000) / currentRate();
    }
  }, 5);
}
function stopGenerator() {
  clearInterval(generator.timer);
  generator.running = false;
}

/* ---------------- Change events ---------------- */

const SOURCES = ["git", "gitops", "k8s_audit", "feature_flag"];
mkdirSync(CHANGE_DIR, { recursive: true });
for (const s of SOURCES) if (!existsSync(join(CHANGE_DIR, `${s}.jsonl`))) writeFileSync(join(CHANGE_DIR, `${s}.jsonl`), "");
const write = (source, record) => appendFileSync(join(CHANGE_DIR, `${source}.jsonl`), JSON.stringify(record) + "\n");

let changeSeq = 0;
const changes = []; // newest last; the distractor flag never leaves the server
const sha7 = () => hex(4).slice(0, 7);

/**
 * Record a change the way it happens in real life and apply it when it would take effect.
 * spec: { via: git|audit|flag, kind, name, field, path, previous, value, message, author, sha, knob?, revertOf?, distractor? }
 */
function recordChange(spec) {
  changeSeq += 1;
  const id = `CHG-${now().toString(36)}-${changeSeq}`;
  const sha = spec.via === "git" ? spec.sha ?? sha7() : null;
  const at = now();
  const attributes = {
    object_kind: spec.kind, object_name: spec.name, ...(spec.kind === "FeatureFlag" ? {} : { namespace: NAMESPACE }), field: spec.field,
    previous_value: String(spec.previous), current_value: String(spec.value), author: spec.author, message: spec.message,
    ...(sha ? { commit_sha: sha, repository: "platform/gitops", path: spec.path } : {}),
  };
  const entry = {
    id, via: spec.via, object: `${spec.kind}/${spec.name}`, field: spec.field, path: spec.path ?? null, previous: String(spec.previous), value: String(spec.value),
    message: spec.message, author: spec.author, commit_sha: sha, committed_at: iso(at), applied_at: null,
    knob: spec.knob ?? null, revert_of: spec.revertOf ?? null, reverted_by: null, distractor: !!spec.distractor,
  };
  changes.push(entry);
  if (changes.length > 200) changes.shift();
  const apply = () => {
    if (spec.knob) {
      config[spec.knob] = spec.value;
      if (spec.knob === "ledgerMemory") rollLedger();
      if (spec.knob === "canaryImage") canaryPod = `payments-api-canary-${hex(4).slice(0, 9)}-${suffix()}`;
      if (spec.knob === "rateLimitTokens") bucket.tokens = Math.min(bucket.tokens, Number(spec.value));
    }
    entry.applied_at = iso(now());
  };
  if (spec.via === "git") {
    write("git", { id, at: iso(at), attributes });
    setTimeout(() => {
      const syncedAt = now();
      write("gitops", { id: `${id}-sync`, at: iso(syncedAt), attributes: { ...attributes, revision: `main@${sha}`, synced_at: iso(syncedAt), verb: "apply" } });
      apply();
    }, SYNC_DELAY_MS);
  } else if (spec.via === "audit") {
    write("k8s_audit", { id, at: iso(at), attributes: { ...attributes, verb: "patch", user: spec.author } });
    apply();
  } else {
    write("feature_flag", { id, at: iso(at), attributes });
    apply();
  }
  return entry;
}

const pendingValue = (knob) => {
  const queued = changes.filter((c) => c.knob === knob && !c.applied_at);
  return queued.length ? queued[queued.length - 1].value : config[knob];
};

function commitKnob(knob, value, opts = {}, via) {
  const spec = KNOBS[knob];
  const previous = pendingValue(knob);
  if (String(previous) === String(value)) return { unchanged: true, knob, value };
  return recordChange({
    via: via ?? spec.via, kind: spec.kind, name: spec.name, field: spec.field, path: spec.path, previous, value, knob,
    message: opts.message ?? `Set ${spec.field.split(".").pop()} to ${value}`, author: opts.author ?? "platform.engineer@kolapata.example",
    sha: opts.sha, revertOf: opts.revertOf,
  });
}

function distractor(key) {
  const d = DISTRACTORS[key];
  return recordChange({ ...d, previous: d.from, value: d.to, distractor: true });
}

/** Revert one change, the way an on-call engineer merges a revert PR (or undoes a kubectl patch). */
function revertChange(id, author = "oncall.engineer@kolapata.example") {
  const target = changes.find((c) => c.id === id);
  if (!target) return { error: "unknown-change" };
  if (target.revert_of) return { error: "is-a-revert" };
  if (target.reverted_by) return { error: "already-reverted", by: target.reverted_by };
  const [kind, ...name] = target.object.split("/");
  const knobValue = (v) => (target.knob && KNOBS[target.knob].type !== "string" ? Number(v) : v);
  const entry = recordChange({
    via: target.via, kind, name: name.join("/"), field: target.field, path: target.path, previous: knobValue(target.value), value: knobValue(target.previous),
    knob: target.knob, author, message: `Revert "${target.message}"`, revertOf: target.id, distractor: target.distractor,
  });
  target.reverted_by = entry.id;
  if (drill.status !== "idle") drill.actions.push({ at: iso(now()), kind: "revert", change: target.id, object: target.object, field: target.field, correct: drill.root.includes(target.id) });
  return entry;
}

/* ---------------- Scenarios and drills ---------------- */

const timers = new Set();
const after = (ms, fn) => { const t = setTimeout(() => { timers.delete(t); fn(); }, ms); timers.add(t); return t; };
const clearScenarioTimers = () => { for (const t of timers) clearTimeout(t); timers.clear(); };

const ramps = new Map();
/** Move a dependency value gradually, as real degradations do. */
function ramp(knob, target, ms) {
  clearInterval(ramps.get(knob));
  const from = Number(config[knob]), started = now();
  const timer = setInterval(() => {
    const f = Math.min(1, (now() - started) / ms);
    const v = from + (target - from) * f;
    config[knob] = knob === "ledgerLatencyMs" ? Math.round(v) : Math.round(v * 1000) / 1000;
    if (f >= 1) { clearInterval(timer); ramps.delete(knob); }
  }, 500);
  ramps.set(knob, timer);
}

let active = null; // { id, started_at, root }
const ctx = {
  commit: (knob, value, opts) => commitKnob(knob, value, opts, "git"),
  audit: (knob, value, opts) => commitKnob(knob, value, opts, "audit"),
  value: (knob) => pendingValue(knob),
  after,
  ramp,
  spike: (factor, ms) => addSpike(factor, ms, "campaign"),
  distractor,
};

function runScenario(id) {
  const scenario = SCENARIOS.find((s) => s.id === id);
  if (!scenario) return null;
  const { root } = scenario.run(ctx);
  active = { id, started_at: iso(now()), root };
  return active;
}

const drill = { status: "idle", id: null, scenario: null, armed_at: null, onset_at: null, impact_at: null, recovered_at: null, revealed: false, root: [], actions: [], distractors: [] };
function startDrill(scenarioId) {
  restoreAll({ quiet: true });
  const scenario = scenarioId ? SCENARIOS.find((s) => s.id === scenarioId) : pick(SCENARIOS);
  if (!scenario) return { error: "unknown-scenario" };
  const delay = 20_000 + Math.random() * 40_000;
  const noise = Object.keys(DISTRACTORS).filter((k) => k !== "ledger-connect-timeout").sort(() => Math.random() - 0.5);
  Object.assign(drill, { status: "armed", id: `DRILL-${hex(3).toUpperCase()}`, scenario: scenario.id, armed_at: iso(now()), onset_at: null, impact_at: null, recovered_at: null, revealed: false, root: [], actions: [], distractors: [] });
  healthySince = null;
  const before = 1 + Math.floor(Math.random() * 2);
  for (let i = 0; i < before; i += 1) after(Math.random() * (delay - 4000), () => drill.distractors.push(distractor(noise[i]).id));
  after(delay + 15_000 + Math.random() * 45_000, () => drill.distractors.push(distractor(noise[before]).id));
  after(delay, () => {
    drill.status = "live";
    drill.onset_at = iso(now());
    drill.root = runScenario(scenario.id).root;
  });
  return publicDrill();
}

// Impact and recovery, judged from what customers saw: 5xx share, 429 share and p95 latency.
const impactNow = () => {
  const last = seconds.slice(-6, -1);
  const total = last.reduce((n, b) => n + b.ok + b.failed + b.limited + b.declined, 0);
  if (total < 20) return false;
  const failed = last.reduce((n, b) => n + b.failed, 0) / total;
  const limited = last.reduce((n, b) => n + b.limited, 0) / total;
  const ms = last.flatMap((b) => b.ms).sort((a, b) => a - b);
  return failed > 0.01 || limited > 0.02 || (ms[Math.floor(ms.length * 0.95)] ?? 0) > 300;
};
let healthySince = null;
setInterval(() => {
  if (drill.status !== "live") return;
  const hurt = impactNow();
  if (hurt && !drill.impact_at) drill.impact_at = iso(now());
  if (drill.impact_at && !drill.recovered_at) {
    if (hurt) healthySince = null;
    else if (!healthySince) healthySince = now();
    else if (now() - healthySince >= 30_000) { drill.recovered_at = iso(healthySince); drill.status = "recovered"; }
  }
}, 1000).unref();

function publicDrill() {
  const show = drill.revealed;
  const scenario = SCENARIOS.find((s) => s.id === drill.scenario);
  const secs = (a, b) => (a && b ? Math.round((Date.parse(b) - Date.parse(a)) / 1000) : null);
  return {
    status: drill.status, id: drill.id, armed_at: drill.armed_at, impact_at: drill.impact_at, recovered_at: drill.recovered_at, revealed: show,
    actions: drill.actions.map(({ correct, ...a }) => (show ? { ...a, correct } : a)),
    report: show && scenario ? {
      scenario: { id: scenario.id, title: scenario.title, kind: scenario.kind, pattern: scenario.pattern, expect: scenario.expect, fix: scenario.fix },
      onset_at: drill.onset_at, root: drill.root, distractors: drill.distractors,
      time_to_impact_s: secs(drill.onset_at, drill.impact_at), time_to_recover_s: secs(drill.impact_at, drill.recovered_at),
      right_reverts: drill.actions.filter((a) => a.kind === "revert" && a.correct).length,
      wrong_reverts: drill.actions.filter((a) => a.kind === "revert" && !a.correct).length,
    } : null,
  };
}

function restoreAll({ quiet = false } = {}) {
  clearScenarioTimers();
  for (const t of ramps.values()) clearInterval(t);
  ramps.clear();
  generator.spikes = [];
  const out = [];
  for (const [knob, spec] of Object.entries(KNOBS)) {
    if (spec.via === "none") { config[knob] = spec.initial; continue; }
    const r = commitKnob(knob, spec.initial, { message: `Restore ${spec.field.split(".").pop()} to ${spec.initial}`, author: "oncall.engineer@kolapata.example" });
    if (!r.unchanged) out.push(r);
  }
  active = null;
  if (!quiet && drill.status !== "idle") drill.actions.push({ at: iso(now()), kind: "restore-all" });
  if (quiet) Object.assign(drill, { status: "idle", id: null, scenario: null, revealed: false });
  return out;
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
  backend.checked_at = iso(now());
}
pollBackend();
setInterval(pollBackend, 5000).unref();

/* ---------------- State for the control page ---------------- */

const p95 = (list) => { if (!list.length) return null; const s = list.slice().sort((a, b) => a - b); return s[Math.min(s.length - 1, Math.floor(s.length * 0.95))]; };
function state() {
  const window = seconds.slice(-61, -1);
  const sum = (k) => window.reduce((n, b) => n + b[k], 0);
  const ok = sum("ok"), failed = sum("failed"), limited = sum("limited"), declined = sum("declined");
  const total = ok + failed + limited + declined;
  const last5 = window.slice(-5);
  const hidden = drill.status !== "idle" && !drill.revealed;
  return {
    service: SERVICE,
    config, initial: INITIAL,
    pending: changes.filter((c) => c.knob && !c.applied_at).map(({ id, knob, value }) => ({ id, knob, value })),
    pool: { active: pool.active, queued: pool.queue.length },
    ledger: { pods: ledgerPods.map(({ name, state: s, ready, restarts, reason, lastTermination }) => ({ name, state: s, ready, restarts, reason, last_termination: lastTermination ?? null })), capacity: LEDGER_CAPACITY },
    canary: config.canaryWeight > 0 ? { pod: canaryPod, image: config.canaryImage, weight: config.canaryWeight } : null,
    rate_limit: { tokens_per_second: config.rateLimitTokens, available: Math.floor(bucket.tokens) },
    last_60s: { ok, failed, limited, declined, total, failure_rate: total ? failed / total : null, limited_rate: total ? limited / total : null, decline_rate: total ? declined / total : null },
    throughput: last5.length ? last5.reduce((n, b) => n + b.ok + b.failed + b.limited + b.declined, 0) / last5.length : 0,
    p95_ms: p95(window.slice(-10).flatMap((b) => b.ms)),
    signals_10s: window.slice(-10).reduce((acc, b) => {
      for (const [k, v] of Object.entries(b.flags)) acc.flags[k] = (acc.flags[k] ?? 0) + v;
      acc.retries += b.retries;
      return acc;
    }, { flags: {}, retries: 0, restarts: ledgerPods.reduce((n, p) => n + p.restarts, 0), ready: readyLedger().length }),
    per_second: window.map(({ t, ok: o, failed: f, limited: l, declined: d, ms }) => ({ t, ok: o, failed: f, limited: l, declined: d, p95: p95(ms) })),
    recent: recent.slice(-40).reverse(),
    generator: { running: generator.running, rps: generator.rps, profile: generator.profile, sent: generator.sent, current: Math.round(currentRate()), spike: generator.spikes[0] ? { factor: generator.spikes[0].factor, label: generator.spikes[0].label, ends_at: iso(generator.spikes[0].to) } : null },
    changes: changes.slice(-25).reverse().map(({ distractor: _d, ...c }) => c),
    scenarios: SCENARIOS.map(({ id, title, kind, pattern, expect, fix }) => ({ id, title, kind, pattern, expect, fix })),
    active: hidden ? null : active,
    drill: publicDrill(),
    telemetry: { otlp: OTLP || null, ...exportStats, budget_per_hour: LOGS_PER_HOUR },
    backend,
    sync_delay_ms: SYNC_DELAY_MS,
    change_dir: CHANGE_DIR,
  };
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
    req.on("end", () => { try { const v = raw ? JSON.parse(raw) : {}; ok(v && typeof v === "object" && !Array.isArray(v) ? v : null); } catch { ok(null); } });
  });
const ALIASES = { "ledger-errors": "ledger-outage", retries: "retry-storm", "ledger-slow": "slow-ledger" };
const validKnobValue = (k, v) => {
  const spec = KNOBS[k];
  if (!spec) return false;
  if (spec.type === "string") return typeof v === "string" && v.length > 0 && v.length < 80;
  return typeof v === "number" && Number.isFinite(v) && v >= 0 && (spec.max === undefined || v <= spec.max);
};
const drillHidden = () => drill.status !== "idle" && !drill.revealed;

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", "http://sim");
  const path = url.pathname;
  try {
    if (req.method === "POST" && path === "/v1/payments/charge") {
      const out = await processPayment((await readBody(req)) ?? {}, "api");
      return json(res, out.http_status, out);
    }
    if (req.method === "GET" && path === "/metrics") {
      res.writeHead(200, { "content-type": "text/plain; version=0.0.4" });
      return res.end(metricsText());
    }
    if (req.method === "GET" && path === "/state") return json(res, 200, state());
    if (req.method === "GET" && path === "/healthz") return json(res, 200, { status: "ok" });
    if (req.method === "POST" && path === "/payments/random") {
      const body = (await readBody(req)) ?? {};
      const count = Math.max(1, Math.min(500, Number(body.count) || 1));
      if (count === 1) return json(res, 200, await processPayment({}, "manual"));
      const all = await Promise.all(Array.from({ length: count }, () => processPayment({}, "burst")));
      return json(res, 200, all.reduce((t, p) => ({ ...t, [p.status]: (t[p.status] ?? 0) + 1 }), { count }));
    }
    if (req.method === "POST" && path === "/traffic") {
      const body = await readBody(req);
      if (!body) return json(res, 400, { error: "invalid-json" });
      if (body.rps !== undefined) {
        const rps = Number(body.rps);
        if (!Number.isFinite(rps) || rps <= 0) return json(res, 400, { error: "invalid-rps" });
        generator.rps = Math.max(1, Math.min(400, Math.round(rps)));
      }
      if (body.profile !== undefined) {
        if (!["steady", "realistic"].includes(body.profile)) return json(res, 400, { error: "invalid-profile" });
        generator.profile = body.profile;
      }
      if (body.running === true) startGenerator();
      if (body.running === false) stopGenerator();
      return json(res, 200, state().generator);
    }
    if (req.method === "POST" && path === "/scenarios") {
      const body = await readBody(req);
      const id = ALIASES[body?.id] ?? body?.id;
      if (drillHidden()) return json(res, 409, { error: "drill-running" });
      if (!SCENARIOS.some((s) => s.id === id)) return json(res, 400, { error: "unknown-scenario", scenarios: SCENARIOS.map((s) => s.id) });
      drill.status = "idle";
      return json(res, 202, runScenario(id));
    }
    if (req.method === "POST" && path === "/restore") return json(res, 202, { changes: restoreAll() });
    if (req.method === "POST" && path === "/drill") {
      const body = (await readBody(req)) ?? {};
      if (body.action === "start") {
        const out = startDrill(body.scenario);
        return out.error ? json(res, 400, out) : json(res, 202, out);
      }
      if (body.action === "reveal") {
        if (drill.status === "idle") return json(res, 409, { error: "no-drill" });
        drill.revealed = true;
        return json(res, 200, publicDrill());
      }
      if (body.action === "end") { restoreAll({ quiet: true }); return json(res, 200, publicDrill()); }
      return json(res, 400, { error: "unknown-action", actions: ["start", "reveal", "end"] });
    }
    const revert = path.match(/^\/changes\/([A-Za-z0-9-]+)\/revert$/);
    if (req.method === "POST" && revert) {
      const out = revertChange(revert[1]);
      return out.error ? json(res, 409, out) : json(res, 202, out);
    }
    // The first fault script's interface: presets map onto scenarios, a knob commits directly.
    if (req.method === "POST" && path === "/faults") {
      const body = await readBody(req);
      if (!body) return json(res, 400, { error: "invalid-json" });
      if (body.preset === "restore") return json(res, 202, { changes: restoreAll() });
      if (body.preset) {
        const id = ALIASES[body.preset] ?? body.preset;
        if (!SCENARIOS.some((s) => s.id === id)) return json(res, 400, { error: "unknown-fault", scenarios: SCENARIOS.map((s) => s.id) });
        if (drillHidden()) return json(res, 409, { error: "drill-running" });
        const started = runScenario(id);
        return json(res, 202, { scenario: id, changes: changes.filter((c) => started.root.includes(c.id)) });
      }
      if (body.knob) {
        if (!validKnobValue(body.knob, body.value)) return json(res, 400, { error: "invalid-value", knob: body.knob, value: body.value, knobs: Object.keys(KNOBS) });
        if (KNOBS[body.knob].via === "none") { ramp(body.knob, body.value, 1000); return json(res, 202, { changes: [{ knob: body.knob, value: body.value, dependency: true }] }); }
        return json(res, 202, { changes: [commitKnob(body.knob, body.value, { author: body.author, message: body.message })] });
      }
      return json(res, 400, { error: "unknown-fault" });
    }
    if (req.method === "GET" && (path === "/" || path === "/control")) {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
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
