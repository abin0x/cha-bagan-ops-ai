// Stand-in for the Django SLO API (backend/entrypoints/api/slo.py) so the console
// and its tests run without Python. It mirrors backend/core/slo/engine.py and the
// JSON shape of backend/entrypoints/api/presenters.py, field for field.
// Only the corrected Part I datasets are bundled here; the real backend also
// serves original/scenario-A…H.
//
//   GET /api/datasets
//   GET /api/datasets/<set>/<name>/slo?objective=0.99&as_of=<ISO time>

import { readFileSync } from "node:fs";

const DATA = JSON.parse(readFileSync(new URL("./data/fixtures.json", import.meta.url), "utf8"));
const POLICY = JSON.parse(readFileSync(new URL("./config/backend-slo.json", import.meta.url), "utf8"));

const MIN = 60_000;
const BURN_STATUS_TEXT = {
  no_requests: "undefined: no requests in the window",
  no_budget: "undefined: an objective of 100% leaves no error budget",
};
const ALERT_TEXT = {
  page: "Page: a tier whose action is page is firing",
  ticket: "Ticket: tiers are firing, none of them pages. Recorded, nobody is paged",
  none: "No tier is firing",
};
const HISTORY_TEXT = {
  observed: "the rate of the telemetry that exists stands for the whole window",
  clean_prior: "the part of the window with no telemetry is taken as error-free at the same traffic",
};

export class BackendError extends Error {
  constructor(status, code, message, field) {
    super(message);
    this.status = status;
    this.code = code;
    this.field = field;
  }
}

const round = (v, d = 6) => (v === null || v === undefined ? null : Math.round(v * 10 ** d) / 10 ** d);
const strip = (s) => (s.includes(".") ? s.replace(/0+$/, "").replace(/\.$/, "") : s);
const percent = (v) => (v === null ? "undefined" : `${strip((v * 100).toFixed(3))}%`);
const times = (v) => (v === null ? "undefined" : `${strip(v.toFixed(2))}×`);
const parseSpan = (s) => Number(s.slice(0, -1)) * { m: 1, h: 60, d: 1440 }[s.slice(-1)] * MIN;
function span(ms) {
  const sec = Math.round(ms / 1000);
  for (const [size, unit] of [[86400, "d"], [3600, "h"], [60, "m"]]) if (sec >= size && sec % size === 0) return `${sec / size}${unit}`;
  return `${sec}s`;
}
const burnOf = (errors, valid, budget) =>
  valid === 0 ? { value: null, status: "no_requests" } : budget === 0 ? { value: null, status: "no_budget" } : { value: errors / valid / budget, status: "ok" };
const rateOf = (errors, valid) => (valid ? errors / valid : null);
const burnJson = (b) => ({ value: round(b.value, 4), status: b.status, text: b.value !== null ? times(b.value) : BURN_STATUS_TEXT[b.status] });

/** Offset-preserving ISO text, as Python's datetime.isoformat() gives it. */
function isoAt(ms, offset = "+06:00") {
  const sign = offset[0] === "-" ? -1 : 1;
  const [h, m] = offset.slice(1).split(":").map(Number);
  const local = new Date(ms + sign * (h * 60 + m) * MIN).toISOString().slice(0, 19);
  return `${local}${offset}`;
}

/** backend/core/slo/engine.py alert_of: only a firing tier whose action is "page" pages. */
function alertOf(tiers) {
  const page = tiers.filter((t) => t.state === "firing" && t.action === "page").map((t) => t.tier);
  const ticket = tiers.filter((t) => t.state === "firing" && t.action !== "page").map((t) => t.tier);
  const undecided = tiers.filter((t) => t.state === "no_data" || t.state === "undefined").map((t) => t.tier);
  const route = page.length ? "page" : ticket.length ? "ticket" : "none";
  return { route, page_tiers: page, ticket_tiers: ticket, undecided_tiers: undecided, text: ALERT_TEXT[route] };
}

export function datasets() {
  return { datasets: DATA.scenarios.map((s) => `corrected/scenario-${s.id}`), clock: "fixture" };
}

const RULES = [
  { id: "canary-route", field: "is_canary", describe: "is_canary = true", col: "canary" },
  { id: "mesh-local-rate-limit", field: "mesh_rejected", describe: "mesh_rejected = true", col: "mesh_rejected" },
  { id: "retried-attempt", field: "attempt_number", describe: "attempt_number > 1", col: "retry" },
];

export function datasetSlo(group, name, params, only = null) {
  const m = /^scenario-([A-H])$/.exec(name);
  const scenario = group === "corrected" && m ? DATA.scenarios.find((s) => s.id === m[1]) : null;
  if (!scenario) throw new BackendError(404, "unknown_dataset", `no dataset ${group}/${name}`);

  let objective = POLICY.objective;
  const rawObjective = (params.get("objective") ?? "").trim();
  if (rawObjective) {
    const o = Number(rawObjective);
    if (!Number.isFinite(o) || o <= 0 || o > 1) throw new BackendError(400, "bad_request", `objective must be above 0 and at most 1, got ${rawObjective}`);
    objective = o;
  }
  const budget = 1 - objective;

  const start = Date.parse(scenario.window.start);
  const end = Date.parse(scenario.window.end);
  let decision = end;
  const rawAsOf = (params.get("as_of") ?? "").trim().replace(" ", "+");
  if (rawAsOf) {
    if (!/[zZ]|[+-]\d\d:\d\d$/.test(rawAsOf)) throw new BackendError(400, "bad_request", "as_of must carry a UTC offset");
    const t = Date.parse(rawAsOf);
    if (Number.isNaN(t)) throw new BackendError(400, "bad_request", `as_of is not an ISO 8601 time: '${rawAsOf}'`);
    if (t < start || t > end) throw new BackendError(400, "bad_request", "as_of must lie inside the telemetry window");
    decision = t;
  }

  const cols = scenario.counts_columns;
  const ix = Object.fromEntries(cols.map((c, i) => [c, i]));
  const enabled = RULES.map((r, i) => (POLICY.exclusions[r.id] !== false ? i : -1)).filter((i) => i >= 0);
  const classes = new Map(); // key "m0m1m2|outcome" → count
  const kept = []; // [ms, failed, n]
  const buckets = new Map(); // minute index → [valid, errors, excluded]
  for (const row of scenario.counts) {
    if (only && row[ix.service] !== only) continue;
    const t = start + row[ix.bucket30s] * 30_000;
    if (t >= decision) continue;
    const n = row[ix.n];
    const outcome = row[ix.outcome];
    const matches = RULES.map((r) => row[ix[r.col]] === 1);
    const key = `${matches.map(Number).join("")}|${outcome}`;
    classes.set(key, (classes.get(key) ?? 0) + n);
    const b = Math.floor((t - start) / parseSpan(POLICY.timeline_bucket));
    const counts = buckets.get(b) ?? [0, 0, 0];
    if (enabled.some((i) => matches[i])) counts[2] += n;
    else if (outcome === "success" || outcome === "error") {
      kept.push([t, outcome === "error", n]);
      counts[0] += n;
      counts[1] += outcome === "error" ? n : 0;
    }
    buckets.set(b, counts);
  }
  const entries = [...classes.entries()].map(([k, c]) => {
    const [bits, outcome] = k.split("|");
    return { m: bits.split("").map((x) => x === "1"), outcome, c };
  });
  const indicator = (active) => {
    let valid = 0;
    let errors = 0;
    for (const e of entries) {
      if (active.some((i) => e.m[i]) || (e.outcome !== "success" && e.outcome !== "error")) continue;
      valid += e.c;
      if (e.outcome === "error") errors += e.c;
    }
    return [valid, errors];
  };
  const sum = (f) => entries.reduce((a, e) => a + (f(e) ? e.c : 0), 0);
  const total = sum(() => true);
  const rawErrors = sum((e) => e.outcome === "error");
  const unclassified = sum((e) => e.outcome !== "success" && e.outcome !== "error");
  const [valid, errors] = indicator(enabled);
  const excluded = sum((e) => enabled.some((i) => e.m[i]));

  const exclusions = RULES.map((r, index) => {
    const on = enabled.includes(index);
    const others = enabled.filter((i) => i !== index);
    const matched = sum((e) => e.m[index]);
    const matchedErrors = sum((e) => e.m[index] && e.outcome === "error");
    const only = sum((e) => e.m[index] && !others.some((i) => e.m[i]));
    const [vw, ew] = indicator(others);
    const rw = rateOf(ew, vw);
    return {
      rule: r.id,
      condition: r.describe,
      enabled: on,
      matched,
      matched_errors: matchedErrors,
      removed: on ? matched : 0,
      removed_errors: on ? matchedErrors : 0,
      removed_only_by_this: on ? only : 0,
      without: { valid: vw, errors: ew, error_rate: round(rw), error_rate_text: percent(rw), burn: burnJson(burnOf(ew, vw, budget)) },
    };
  });

  const windowBurn = (length) => {
    const from = decision - length;
    let v = 0;
    let e = 0;
    for (const [t, failed, n] of kept) if (t >= from && t < decision) {
      v += n;
      if (failed) e += n;
    }
    const covered = Math.max(Math.min(decision, end) - Math.max(from, start), 0);
    const coverage = covered / length;
    const observed = burnOf(e, v, budget);
    const clean = observed.value !== null ? observed.value * coverage : null;
    const decisive = POLICY.long_window_history === "clean_prior" && observed.value !== null ? { value: clean, status: "ok" } : observed;
    return {
      json: {
        length: span(length),
        covered: span(covered),
        coverage: round(coverage),
        coverage_text: percent(coverage),
        valid: v,
        errors: e,
        burn_observed: round(observed.value, 4),
        burn_observed_text: times(observed.value),
        burn_clean_prior: round(clean, 4),
        burn_clean_prior_text: times(clean),
        decisive: burnJson(decisive),
      },
      decisive,
    };
  };
  const cmp = (value, factor) => (POLICY.tier_comparison === ">" ? value > factor : value >= factor);
  const tiers = POLICY.burn_rate_ladder.map((t) => {
    const long = windowBurn(parseSpan(t.long));
    const short = windowBurn(parseSpan(t.short));
    const statuses = [long.decisive.status, short.decisive.status];
    const state = statuses.includes("no_requests")
      ? "no_data"
      : statuses.includes("no_budget")
        ? "undefined"
        : cmp(long.decisive.value, t.factor) && cmp(short.decisive.value, t.factor) ? "firing" : "quiet";
    return { tier: t.tier, factor: round(t.factor, 4), factor_text: times(t.factor), action: t.action, state, long: long.json, short: short.json };
  });

  const bucketMs = parseSpan(POLICY.timeline_bucket);
  const timeline = [...buckets.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([i, [v, e, x]]) => {
      const t = start + i * bucketMs;
      const r = rateOf(e, v);
      return { start: isoAt(t), label: isoAt(t).slice(11, 16), valid: v, errors: e, excluded: x, error_rate: round(r), error_rate_text: percent(r), burn: burnJson(burnOf(e, v, budget)) };
    });

  const rawRate = rateOf(rawErrors, total);
  const rate = rateOf(errors, valid);
  return {
    dataset_id: `${group}/${name}`,
    service: only ?? POLICY.service,
    measured_at: POLICY.measured_at,
    objective: round(objective),
    objective_text: percent(objective),
    budget_text: percent(budget),
    window: { start: isoAt(start), end: isoAt(end) },
    decision_time: isoAt(decision),
    raw: { requests: total, errors: rawErrors, error_rate: round(rawRate), error_rate_text: percent(rawRate), unclassified },
    indicator: { valid, errors, excluded, error_rate: round(rate), error_rate_text: percent(rate), burn: burnJson(burnOf(errors, valid, budget)) },
    exclusions,
    ladder: {
      comparison: POLICY.tier_comparison,
      long_window_history: POLICY.long_window_history,
      long_window_history_text: HISTORY_TEXT[POLICY.long_window_history],
      firing: tiers.filter((t) => t.state === "firing").map((t) => t.tier),
      alert: alertOf(tiers),
      tiers,
    },
    timeline,
    time_base: { decision_time: isoAt(decision), platform_time: isoAt(end), skew_seconds: (end - decision) / 1000 },
  };
}

const BASIS_TEXT = {
  edge_requests: "request observations at the edge name this service",
  no_edge_observations: "on the edge path, but no request observation names it; nothing is estimated",
  internal_metrics_only: "off the edge path: no user-facing objective, internal metrics only",
};

/** backend/core/usecases/slo.py _names: a label value is the service, or addresses it. */
function names(labels, service) {
  return Object.values(labels ?? {}).some((v) => {
    const text = String(v);
    return text === service || text.includes(`|${service}.`) || text.startsWith(`${service}.`);
  });
}

/** GET /api/datasets/<set>/<name>/services: one entry per service in the dataset directory. */
export function datasetServices(group, name) {
  const m = /^scenario-([A-H])$/.exec(name);
  const scenario = group === "corrected" && m ? DATA.scenarios.find((s) => s.id === m[1]) : null;
  if (!scenario) throw new BackendError(404, "unknown_dataset", `no dataset ${group}/${name}`);
  const serviceCol = scenario.counts_columns.indexOf("service");
  const services = (scenario.context?.services ?? []).map((entry) => {
    const internal = (scenario.metric_series ?? [])
      .filter((s) => names(s.labels, entry.id))
      .map((s) => ({ id: s.id, name: s.name, labels: s.labels ?? {}, value: s.value ?? null }));
    if (!entry.edge_path) {
      return { service: entry.id, owner: entry.owner ?? "", edge_path: false, basis: "internal_metrics_only", basis_text: BASIS_TEXT.internal_metrics_only, slo: null, internal_metrics: internal };
    }
    const seen = scenario.counts.some((r) => r[serviceCol] === entry.id);
    const { time_base, ...report } = datasetSlo(group, name, new URLSearchParams(), entry.id); // eslint-disable-line @typescript-eslint/no-unused-vars
    const basis = seen ? "edge_requests" : "no_edge_observations";
    return { service: entry.id, owner: entry.owner ?? "", edge_path: true, basis, basis_text: BASIS_TEXT[basis], slo: report, internal_metrics: internal };
  });
  return { dataset_id: `${group}/${name}`, services };
}

/* ---- Contract read paths (backend/entrypoints/api/contract.py) ---- */

const LOOK_BACK_MS = 30 * 24 * 3600_000;

function contractDataset(params) {
  const id = (params.get("dataset") ?? "").trim();
  if (!id) throw new BackendError(400, "invalid-field", "dataset is required; list them at /api/datasets", "dataset");
  const [group, name] = id.split("/");
  const m = /^scenario-([A-H])$/.exec(name ?? "");
  const scenario = group === "corrected" && m ? DATA.scenarios.find((s) => s.id === m[1]) : null;
  if (!scenario) throw new BackendError(404, "not-found", `no dataset ${id}`, "dataset");
  return { id, group, name, scenario };
}

/** GET /services?dataset=<id> */
export function contractServices(params) {
  const { id, scenario } = contractDataset(params);
  const ctx = scenario.context ?? {};
  return {
    dataset_id: id,
    edge_path: ctx.edge_path ?? [],
    declared_emergency_pattern: ctx.declared_emergency_pattern ?? null,
    services: (ctx.services ?? []).map((s) => ({ id: s.id, owner: s.owner, edge_path: !!s.edge_path })),
  };
}

/** GET /revisions?dataset=<id>&object=<Kind/name> — git revisions in the 30 days before the decision. */
export function contractRevisions(params) {
  const { id, scenario } = contractDataset(params);
  const from = Date.parse(scenario.window.start) - LOOK_BACK_MS;
  const to = Date.parse(scenario.window.end) + 1000;
  const wanted = (params.get("object") ?? "").trim();
  const revisions = (scenario.config_revisions ?? [])
    .filter((r) => {
      const t = Date.parse(r.committed_at);
      return t >= from && t < to;
    })
    .sort((a, b) => Date.parse(a.committed_at) - Date.parse(b.committed_at))
    .map((a) => ({
      id: a.id,
      dataset_id: id,
      source: "git",
      repository: a.repository ?? null,
      path: a.path ?? null,
      object: `${a.object_kind}/${a.object_name}`,
      field: a.field ?? null,
      previous_value: a.previous_value ?? null,
      current_value: a.current_value ?? null,
      commit_sha: a.commit_sha ?? null,
      author: a.author ?? null,
      committed_at: a.committed_at ?? null,
      merged_at: a.merged_at ?? null,
      synced_at: a.synced_at ?? null,
      message: a.message ?? null,
      is_emergency: !!a.is_emergency,
    }))
    .filter((r) => !wanted || r.object === wanted);
  return { dataset_id: id, total: revisions.length, revisions };
}

/** GET /slo[?dataset=<id>&objective=] — the policy, with the evaluation when a dataset is named. */
export function contractSlo(params) {
  let objective = POLICY.objective;
  const raw = (params.get("objective") ?? "").trim();
  if (raw) {
    const o = Number(raw);
    if (!Number.isFinite(o) || o <= 0 || o > 1) throw new BackendError(400, "invalid-field", `objective must be above 0 and at most 1, got ${raw}`, "objective");
    objective = o;
  }
  const pageFactors = POLICY.burn_rate_ladder.filter((t) => t.action === "page").map((t) => t.factor);
  const body = {
    service: POLICY.service,
    measured_at: POLICY.measured_at,
    objective: round(objective),
    objective_text: percent(objective),
    window_days: POLICY.window_days,
    exclusions: RULES.map((r) => ({ id: r.id, enabled: POLICY.exclusions[r.id] !== false, condition: r.describe })),
    ladder: POLICY.burn_rate_ladder.map((t) => ({ tier: t.tier, long: t.long, short: t.short, factor: round(t.factor, 4), action: t.action })),
    tier_comparison: POLICY.tier_comparison,
    long_window_history: POLICY.long_window_history,
    page_threshold: pageFactors.length ? round(Math.min(...pageFactors), 4) : null,
    evaluation: null,
  };
  if (params.get("dataset")) {
    const { group, name } = contractDataset(params);
    body.evaluation = datasetSlo(group, name, raw ? new URLSearchParams({ objective: raw }) : new URLSearchParams());
  }
  return body;
}

const LOG_FIELDS = new Set(["id", "timestamp", "service", "level", "message", "trace_id"]);

/** GET /observations?dataset=<id> */
export function contractObservations(params) {
  const { id, scenario } = contractDataset(params);
  const ix = Object.fromEntries(scenario.counts_columns.map((c, i) => [c, i]));
  const groups = new Map();
  let rows = 0;
  for (const r of scenario.counts) {
    const key = `${r[ix.route]}\u0000${r[ix.service]}\u0000${r[ix.outcome]}`;
    const g = groups.get(key) ?? { route: r[ix.route], service: r[ix.service], outcome: r[ix.outcome], n: 0, retry: 0, canary: 0, mesh_rejected: 0 };
    const n = r[ix.n];
    g.n += n;
    if (r[ix.retry]) g.retry += n;
    if (r[ix.canary]) g.canary += n;
    if (r[ix.mesh_rejected]) g.mesh_rejected += n;
    groups.set(key, g);
    rows += n;
  }
  const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  return {
    dataset_id: id,
    window: { start: scenario.window.start, end: scenario.window.end },
    decision_time: scenario.window.end,
    request_rows: rows,
    requests: [...groups.values()].sort((a, b) => cmp(a.route, b.route) || cmp(a.service, b.service) || cmp(a.outcome, b.outcome)),
    metrics: (scenario.metric_series ?? []).map((s) => ({ id: s.id, name: s.name, labels: s.labels ?? {}, kind: "window_total", value: s.value ?? null })),
    logs: (scenario.log_lines ?? []).map((l) => {
      const extra = Object.fromEntries(Object.entries(l).filter(([k]) => !LOG_FIELDS.has(k)));
      return { id: l.id, timestamp: l.timestamp, service: l.service ?? "", level: l.level ?? "", message: l.message ?? "", trace_id: l.trace_id ?? null, ...extra };
    }),
    spans: (scenario.trace_spans ?? []).map((s) => ({ id: s.id, trace_id: s.trace_id, span_id: s.span_id, parent_span_id: s.parent_span_id ?? null, service: s.service ?? "", span_kind: s.span_kind ?? "", status_code: s.status_code ?? "", attributes: s.attributes ?? {} })),
  };
}

/* ---- GET /api/datasets/<set>/<name>/diagnosis (backend/core/usecases/diagnose.py) ----
   Severity (core/decision/severity.py) and amplification (core/slo/amplification.py) are
   mirrored. The attribution engine is not: the stub reports UNATTRIBUTED with that gap,
   and offers no proposal, rather than inventing a cause. */

function severityOf(alert, attribution) {
  const unattributed = attribution.status === "UNATTRIBUTED" || attribution.status === "NEEDS_REVIEW";
  if (attribution.status === "NO_FAILURE") return { level: null, reasons: ["no failed requests"], unattributed: false };
  const reasons = [];
  let level = "SEV-3";
  if (alert.route === "page") {
    level = "SEV-1";
    reasons.push("paging tier firing: " + alert.page_tiers.map((t) => `tier ${t}`).join(", "));
  } else if (alert.route === "ticket") {
    level = "SEV-2";
    reasons.push("ticket tier firing: " + alert.ticket_tiers.map((t) => `tier ${t}`).join(", "));
  }
  if (!reasons.length) reasons.push("failed requests present, no tier firing");
  return { level, reasons, unattributed };
}


/* ---------- Mock attribution: a small port of the backend's mechanism table ----------
   A change is a candidate only when its field can produce a mechanism the telemetry shows.
   Confidence is a class from the kinds of evidence behind it, never a percentage. */
const MECHANISMS = [
  { id: "canary_failure", role: "cause", kind: "configuration", when: ["log:canary", "span:canary"], fields: [/subsets\[/, /weight/], describe: "nearly all failed requests on the canary subset" },
  { id: "local_rate_limit", role: "cause", kind: "configuration", when: ["flag:RL", "log:local_rate_limited"], fields: [/token_bucket\./, /rate_limit/], describe: "429 with flag RL at the proxy that enforces the limit" },
  { id: "connection_pool_overflow", role: "cause", kind: "configuration", when: ["flag:UO", "log:reset reason: overflow"], fields: [/connectionPool\./], describe: "503 with flag UO at the caller's proxy while the upstream reports no errors" },
  { id: "no_healthy_upstream", role: "cause", kind: "configuration", when: ["flag:UH", "log:no healthy upstream"], fields: [/connectionPool\./, /outlierDetection\./], describe: "503 with flag UH, no endpoint left to send to" },
  { id: "pod_crash", role: "cause", kind: "workload", when: ["log:CrashLoopBackOff", "log:Back-off restarting"], fields: [], describe: "a replica restarting or not ready" },
  { id: "upstream_error", role: "cause", kind: "dependency", when: ["leaf:server", "log:upstream returned 5", "log:pool exhausted"], fields: [], describe: "the upstream answering 5xx itself, with no response flag" },
  { id: "retry_amplification", role: "amplifier", kind: "configuration", when: ["flag:URX", "log:retry exhausted"], fields: [/retries\./], describe: "retries multiplying the load on a failing upstream" },
];

function signalHits(scenario, signal, datasetId) {
  const [type, value] = [signal.slice(0, signal.indexOf(":")), signal.slice(signal.indexOf(":") + 1)];
  const v = value.toLowerCase();
  const refs = [];
  if (type === "flag") {
    for (const l of scenario.log_lines) if (l.response_flags === value) refs.push({ dataset_id: datasetId, id: l.id, kind: "log" });
    for (const sp of scenario.trace_spans) if (String(sp.attributes?.response_flags ?? sp.attributes?.["envoy.response_flags"] ?? "") === value) refs.push({ dataset_id: datasetId, id: sp.id, kind: "span" });
  } else if (type === "log") {
    for (const l of scenario.log_lines) if (String(l.message).toLowerCase().includes(v)) refs.push({ dataset_id: datasetId, id: l.id, kind: "log" });
  } else if (type === "leaf") {
    for (const sp of scenario.trace_spans) if (sp.span_kind === "SERVER" && sp.status_code === "ERROR" && !sp.attributes?.response_flags && sp.service !== "gateway-edge") refs.push({ dataset_id: datasetId, id: sp.id, kind: "span" });
  } else if (type === "span") {
    for (const sp of scenario.trace_spans) if (JSON.stringify(sp.attributes ?? {}).toLowerCase().includes(v) && sp.status_code === "ERROR") refs.push({ dataset_id: datasetId, id: sp.id, kind: "span" });
  }
  return refs;
}

const uniq = (refs) => [...new Map(refs.map((r) => [r.id, r])).values()];
const effectiveAt = (r) => r.synced_at ?? r.merged_at ?? r.committed_at;

function mockAttribution(scenario, datasetId, report) {
  if (report.raw.errors === 0) {
    return { status: "NO_FAILURE", confidence: "unknown", cause: null, mechanisms: [], amplifiers: [], ruled_out: [], evidence: [], gaps: [], question: null, blast_radius: null, prior_remediation: null, rollback_target: null, repeat_allowed: true, sources_searched: ["git", "metrics", "logs", "traces"] };
  }
  const windowEnd = Date.parse(scenario.window.end);
  const active = MECHANISMS.map((m) => ({ ...m, evidence: uniq(m.when.flatMap((w) => signalHits(scenario, w, datasetId))) })).filter((m) => m.evidence.length);
  // The error spans corroborate whichever cause is active.
  const errorSpans = scenario.trace_spans.filter((sp) => sp.status_code === "ERROR").slice(0, 2).map((sp) => ({ dataset_id: datasetId, id: sp.id, kind: "span" }));
  const metric = scenario.metric_series.slice(0, 1).map((m) => ({ dataset_id: datasetId, id: m.id, kind: "metric" }));
  const revisions = scenario.config_revisions.filter((r) => Date.parse(effectiveAt(r)) <= windowEnd);
  // Latest revision per object+field: an earlier value of the same field is superseded.
  const latest = new Map();
  for (const r of [...revisions].sort((a, b) => Date.parse(effectiveAt(a)) - Date.parse(effectiveAt(b)))) latest.set(`${r.object_kind}/${r.object_name}#${r.field}`, r);
  const delta = (r, mechanism) => ({
    change_id: r.id, object: `${r.object_kind}/${r.object_name}`, field: r.field, previous_value: r.previous_value, current_value: r.current_value,
    commit_sha: r.commit_sha ?? null, author: r.author ?? null, effective_at: effectiveAt(r), mechanism,
  });
  const causeMech = active.find((m) => m.role === "cause");
  const ampMech = active.find((m) => m.role === "amplifier");
  const causeFields = causeMech ? [...latest.values()].filter((r) => causeMech.fields.some((p) => p.test(r.field))) : [];
  const ampFields = ampMech ? [...latest.values()].filter((r) => ampMech.fields.some((p) => p.test(r.field))) : [];
  const used = new Set([...causeFields, ...ampFields].map((r) => r.id));
  const ruled_out = scenario.config_revisions.filter((r) => !used.has(r.id)).map((r) => ({
    change_id: r.id,
    reason: Date.parse(effectiveAt(r)) > windowEnd
      ? "effective after the failure began"
      : latest.get(`${r.object_kind}/${r.object_name}#${r.field}`) !== r
        ? "superseded by a later change to the same field"
        : causeMech ? `${r.field.split(".").pop()} cannot produce ${causeMech.describe}` : "no active mechanism this field can produce",
  }));
  const mechanisms = active.map((m) => ({ id: m.id, role: m.role, kind: m.kind, evidence: m.evidence }));
  const evidence = uniq([...(causeMech?.evidence ?? []), ...errorSpans, ...metric]);
  const kinds = new Set(evidence.map((e) => e.kind));
  const base = { mechanisms, amplifiers: ampFields.map((r) => delta(r, ampMech.id)), ruled_out, evidence, blast_radius: { affected: report.indicator.errors, total: report.indicator.valid, unit: "requests" }, prior_remediation: null, repeat_allowed: true, sources_searched: ["git:infra/mesh", "metrics", "logs", "traces"] };

  if (!causeMech) {
    return { ...base, status: "UNATTRIBUTED", confidence: "unknown", cause: null, gaps: ["no failure mechanism is visible in the logs, traces or flags"], question: "Is there telemetry from the failing upstream for this window?", rollback_target: null };
  }
  if (causeMech.kind === "dependency") {
    const leaf = scenario.trace_spans.find((sp) => causeMech.evidence.some((e) => e.id === sp.id));
    const upstream = leaf?.service ?? "the upstream";
    return {
      ...base, status: "ATTRIBUTED", confidence: kinds.size >= 2 ? "probable" : "possible",
      cause: { kind: "dependency", object: upstream, mechanism: causeMech.id, scope: upstream, summary: `${upstream} is answering 5xx itself; no configuration change in the lookback can produce that.`, fields: [] },
      gaps: [], question: null, rollback_target: null,
    };
  }
  if (causeMech.kind === "workload") {
    const pod = scenario.log_lines.map((l) => { try { return JSON.parse(l.message).pod; } catch { return null; } }).find(Boolean) ?? "a payments-api replica";
    return {
      ...base, status: "ATTRIBUTED", confidence: kinds.size >= 2 ? "established" : "probable",
      cause: { kind: "workload", object: pod, mechanism: causeMech.id, scope: "one replica", summary: `${pod} is crash-looping; the other replicas carry the traffic.`, fields: [] },
      gaps: [], question: null, rollback_target: null,
    };
  }
  if (!causeFields.length) {
    return {
      ...base, status: "NEEDS_REVIEW", confidence: "possible", cause: null,
      gaps: [`${causeMech.id} is active but no change in the lookback touches a field that can produce it`],
      question: "Was this object changed outside Git (kubectl, a controller) before the failure began?", rollback_target: null,
    };
  }
  const head = causeFields[causeFields.length - 1];
  const object = `${head.object_kind}/${head.object_name}`;
  const zero = causeFields.find((r) => r.previous_value === "0" || r.previous_value === null);
  return {
    ...base, status: "ATTRIBUTED", confidence: kinds.size >= 3 ? "established" : kinds.size === 2 ? "probable" : "possible",
    cause: {
      kind: "configuration", object, mechanism: causeMech.id, scope: head.object_name,
      summary: `${causeFields.map((r) => `${r.field.split(".").pop()} ${r.previous_value} → ${r.current_value}`).join(", ")} on ${object} produces ${causeMech.describe}.`,
      fields: causeFields.map((r) => delta(r, causeMech.id)),
    },
    gaps: [], question: null,
    rollback_target: zero ? { valid: false, reasons: [`the previous value of ${zero.field.split(".").pop()} is ${zero.previous_value ?? "unknown"}, which is not a working limit`] } : { valid: true, reasons: [] },
  };
}

function mockProposal(attribution, datasetId) {
  if (attribution.status === "NO_FAILURE") return null;
  const c = attribution.cause;
  const base = { adapter: "rules-baseline", available: true, failure: null, violations: [], note: "A proposal only: a person approves the exact revision before anything is written." };
  const amp = attribution.amplifiers[0];
  if (c && !c.fields.length && amp) {
    return {
      ...base, accepted: true,
      plan: {
        ladder_level: "mitigate", action: "revert_field", target: amp.object, field: amp.field, to_value: amp.previous_value, additional_changes: [],
        evidence: attribution.evidence.map((e) => e.id).slice(0, 5),
        rationale: `${c.object} is failing on its own; restoring ${amp.field.split(".").pop()} to ${amp.previous_value} stops retries multiplying its load while the owning team recovers it.`,
        idempotency_key: `${datasetId}:${amp.change_id}:revert`,
      },
    };
  }
  if (!c || !c.fields.length || attribution.rollback_target?.valid === false) {
    return { ...base, accepted: true, plan: c ? { ladder_level: "escalate", action: "page_owner", target: c.object, field: null, to_value: null, additional_changes: [], evidence: attribution.evidence.map((e) => e.id).slice(0, 4), rationale: "No safe configuration rollback; hand to the owning team.", idempotency_key: `${datasetId}:escalate` } : null };
  }
  const [first, ...rest] = c.fields;
  return {
    ...base, accepted: true,
    plan: {
      ladder_level: "roll-back", action: "revert_field", target: c.object, field: first.field, to_value: first.previous_value,
      additional_changes: rest.map((d) => `${d.field} → ${d.previous_value}`),
      evidence: attribution.evidence.map((e) => e.id).slice(0, 5),
      rationale: `Restore the values in force before ${first.change_id}; ${c.mechanism.replaceAll("_", " ")} stops when the limit is restored.`,
      idempotency_key: `${datasetId}:${first.change_id}:revert`,
    },
  };
}

export function datasetDiagnosis(group, name) {
  const report = datasetSlo(group, name, new URLSearchParams());
  const scenario = DATA.scenarios.find((s) => `corrected/scenario-${s.id}` === `${group}/${name}`);
  const ix = Object.fromEntries(scenario.counts_columns.map((c, i) => [c, i]));
  let attempts = 0, failed = 0, first = 0, failedFirst = 0;
  for (const r of scenario.counts) {
    const n = r[ix.n];
    const isError = r[ix.outcome] === "error";
    attempts += n;
    if (isError) failed += n;
    if (!r[ix.retry]) {
      first += n;
      if (isError) failedFirst += n;
    }
  }
  const retries = attempts - first;
  const failedRate = attempts ? failed / attempts : null;
  const perFailed = failedFirst ? (failedFirst + retries) / failedFirst : null;
  const load = first ? attempts / first : null;
  const attribution = mockAttribution(scenario, report.dataset_id, report);
  const alert = report.ladder.alert;
  return {
    dataset_id: report.dataset_id,
    decision_time: report.decision_time,
    severity: severityOf(alert, attribution),
    alert: { route: alert.route, text: alert.text },
    indicator: report.indicator,
    attribution,
    amplification: {
      failed_attempt_rate: round(failedRate),
      failed_attempt_rate_text: percent(failedRate),
      attempts_per_failed_request: round(perFailed, 4),
      load_amplification: round(load, 4),
      load_amplification_text: times(load),
      counters: { attempts, failed_attempts: failed, first_attempts: first, failed_first_attempts: failedFirst, retries },
    },
    proposal: mockProposal(attribution, report.dataset_id),
  };
}
