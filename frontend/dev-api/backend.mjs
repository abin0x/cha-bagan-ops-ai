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
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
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
