// Read model for the suggested API in pset_final/docs/API.md:
//   GET /services, GET|PUT /slo, GET /observations, GET /revisions, GET|PUT /agent,
//   POST /agent/fault-replay.
// Every figure is computed from the organiser fixtures (data/fixtures.json, written by
// tools/ingest.mjs) and the configuration in config/*.json. Changing configuration
// recomputes from the same stored counts; nothing is re-ingested and nothing is a constant.

import { readFileSync } from "node:fs";

const DATA = JSON.parse(readFileSync(new URL("./data/fixtures.json", import.meta.url), "utf8"));
const SLO_DEFAULT = JSON.parse(readFileSync(new URL("./config/slo.json", import.meta.url), "utf8"));
const AGENT_DEFAULT = JSON.parse(readFileSync(new URL("./config/agent.json", import.meta.url), "utf8"));
const clone = (o) => JSON.parse(JSON.stringify(o));

export const config = { slo: clone(SLO_DEFAULT), agent: clone(AGENT_DEFAULT), slo_history: [], agent_history: [] };
export function resetConfig() {
  config.slo = clone(SLO_DEFAULT);
  config.agent = clone(AGENT_DEFAULT);
  config.slo_history = [];
  config.agent_history = [];
}

export const SCENARIOS = DATA.scenarios;
const byId = new Map(DATA.scenarios.map((s) => [s.id, s]));
export const scenario = (id) => byId.get(id) ?? null;

/* ---------------- services ---------------- */

const SERVICE_META = {
  "payments-api": { name: "Payments API", note: "The service customers call. Returns 503s when a dependency misbehaves." },
  "ledger-service": { name: "Ledger core", note: "Writes the double-entry ledger. Behind payments-api." },
  "settlement-service": { name: "Settlement", note: "Batch settlement on its own schedule. Off the request path." },
  "kyc-service": { name: "Identity and KYC", note: "Called by payments-api before authorisation." },
  "notification-service": { name: "Notifications", note: "Fan-out to SMS and push. Best-effort; never on the critical path." },
  "fx-rates-service": { name: "FX rates", note: "Cached upstream rates. Near-identical name to fx-rates-cache, deliberately." },
  "fx-rates-cache": { name: "FX rates cache", note: "Separate deployment and owner boundary; called by an internal consumer, off the edge path." },
  "gateway-edge": { name: "Edge gateway", note: "The edge request path. The user-visible SLI is measured here." },
};

export function services() {
  const ctx = DATA.scenarios[0].context;
  const objects = [
    { object: "DestinationRule/ledger-service", kind: "Mesh routing rule", note: "Upstream connection-pool limits for ledger-service." },
    { object: "DestinationRule/ledger-service-canary", kind: "Mesh routing rule", note: "Canary subset; lets canary traffic be excluded from the edge measurement." },
    { object: "DestinationRule/fx-rates-service", kind: "Mesh routing rule", note: "The live one." },
    { object: "DestinationRule/fx-rates-cache", kind: "Mesh routing rule", note: "The near-duplicate: different pool limits and owner, same name shape." },
    { object: "VirtualService/payments-to-ledger", kind: "Mesh route", note: "Per-route timeout and retry policy." },
    { object: "Service/ledger-service", kind: "Kubernetes service", note: "Stable identity that mesh objects refer to." },
    { object: "Deployment/payments-api", kind: "Kubernetes workload", note: "Six replicas in the baseline." },
    { object: "Rollout/payments-api", kind: "Progressive delivery", note: "Canary weight under payments-api in scenario B." },
  ];
  return {
    source: DATA.source,
    edge_path: ctx.edge_path,
    declared_emergency_pattern: ctx.declared_emergency_pattern,
    services: ctx.services.map((s) => ({
      id: s.id,
      name: SERVICE_META[s.id]?.name ?? s.id,
      owner: s.owner,
      edge_path: s.edge_path,
      note: SERVICE_META[s.id]?.note ?? "",
      slo: config.slo.services[s.id] ?? null,
      config_objects: objects.filter((o) => o.object.toLowerCase().includes(s.id.replace("-service", ""))).map((o) => o.object),
    })),
    objects,
    repositories: [
      { repo: "infra/mesh", contents: "DestinationRule, VirtualService manifests", controller: "argocd (self-heal configurable)" },
      { repo: "infra/services", contents: "Deployment, Service manifests", controller: "argocd, different schedule" },
    ],
  };
}

/* ---------------- SLO computation ---------------- */

const WINDOW_SEC = { "5m": 300, "30m": 1800, "1h": 3600, "2h": 7200, "6h": 21600, "1d": 86400, "3d": 259200 };

function matches(rule, row) {
  const [, , , , retry, canary, mesh] = row;
  if (rule.match.is_canary) return canary === 1;
  if (rule.match.mesh_rejected) return mesh === 1;
  if (rule.match.attempt_number_gt) return retry === 1;
  return false;
}

function tally(sc, rules) {
  let total = 0;
  let errors = 0;
  for (const row of sc.counts) {
    if (rules.some((r) => matches(r, row))) continue;
    total += row[7];
    if (row[3] !== "success") errors += row[7];
  }
  return { total, errors, indicator: total ? 1 - errors / total : null };
}

export function slo(scenarioId = "A", { service = "payments-api", declaredHistory = false } = {}) {
  const sc = scenario(scenarioId);
  if (!sc) return null;
  const cfg = config.slo;
  const svc = cfg.services[service] ?? cfg.services["payments-api"];
  const objective = svc.objective;
  const allowed = 1 - objective;
  const enabled = cfg.exclusions.filter((e) => e.enabled);

  const raw = tally(sc, []);
  const applied = tally(sc, enabled);
  const exclusions = cfg.exclusions.map((rule) => {
    let removed = 0;
    let removedErrors = 0;
    const byRoute = {};
    for (const row of sc.counts) {
      if (!matches(rule, row)) continue;
      removed += row[7];
      if (row[3] !== "success") removedErrors += row[7];
      byRoute[row[1]] = (byRoute[row[1]] ?? 0) + row[7];
    }
    const without = tally(sc, enabled.filter((e) => e.id !== rule.id));
    return {
      id: rule.id,
      description: rule.description,
      enabled: rule.enabled,
      match: rule.match,
      removed,
      removed_errors: removedErrors,
      removed_by_route: Object.entries(byRoute).map(([route, n]) => ({ route, n })),
      indicator_without: without.indicator,
      errors_without: without.errors,
      total_without: without.total,
    };
  });

  // Attempts vs user requests (retry amplification, R3).
  let attempts = 0;
  let attemptErrors = 0;
  let firstAttempts = 0;
  for (const row of sc.counts) {
    attempts += row[7];
    if (row[3] !== "success") attemptErrors += row[7];
    if (row[4] === 0) firstAttempts += row[7];
  }

  const dataSec = 300;
  const rps = sc.window.requests_per_second;
  const errRate = applied.total ? applied.errors / applied.total : null;
  const rateOver = (win) => {
    const sec = WINDOW_SEC[win];
    if (sec <= dataSec) return { rate: errRate, basis: "measured", covered_sec: sec };
    if (!declaredHistory) return { rate: null, basis: "insufficient-history", covered_sec: dataSec };
    // Declared healthy history at the fixture's request rate fills the rest of the window.
    const eligible = applied.total + rps * (sec - dataSec) * (applied.total / attempts);
    return { rate: applied.errors / eligible, basis: "declared-history", covered_sec: sec };
  };
  const ladder = cfg.burn_rate_ladder.map((t) => {
    const L = rateOver(t.long);
    const S = rateOver(t.short);
    const lb = L.rate === null ? null : L.rate / allowed;
    const sb = S.rate === null ? null : S.rate / allowed;
    const status = lb === null || sb === null ? "insufficient-history" : lb >= t.factor && sb >= t.factor ? "firing" : sb >= t.factor ? "short-only" : "clear";
    return { ...t, long_burn: lb, short_burn: sb, long_basis: L.basis, short_basis: S.basis, status };
  });

  const windowRequests = rps * 86400 * svc.window_days * (applied.total / attempts);
  const budgetErrors = allowed * windowRequests;
  const consumed = applied.errors / budgetErrors;

  const routes = {};
  for (const row of sc.counts) {
    const r = (routes[row[1]] ??= { route: row[1], requests: 0, errors: 0, excluded: 0 });
    if (enabled.some((e) => matches(e, row))) {
      r.excluded += row[7];
      continue;
    }
    r.requests += row[7];
    if (row[3] !== "success") r.errors += row[7];
  }

  const timeline = [];
  for (let b = 0; b < 10; b++) {
    let t = 0;
    let e = 0;
    let ex = 0;
    for (const row of sc.counts) {
      if (row[0] !== b) continue;
      if (enabled.some((r) => matches(r, row))) {
        ex += row[7];
        continue;
      }
      t += row[7];
      if (row[3] !== "success") e += row[7];
    }
    timeline.push({ t: new Date(Date.parse(sc.window.start) + b * 30000).toISOString(), requests: t, errors: e, excluded: ex, error_rate: t ? e / t : null });
  }

  const firing = ladder.find((t) => t.status === "firing");
  return {
    scenario: { id: sc.id, title: sc.title, reading: sc.reading, corrections: sc.corrections, window: sc.window, rows: sc.rows },
    service,
    config: { objective, window_days: svc.window_days, budgeting_method: svc.budgeting_method, measured_at: svc.measured_at, exclusions: cfg.exclusions, ladder: cfg.burn_rate_ladder, declared_history: declaredHistory },
    indicator: applied.indicator,
    raw_indicator: raw.indicator,
    eligible: applied.total,
    failures: applied.errors,
    raw_total: raw.total,
    raw_failures: raw.errors,
    single_window: { window: "5m", error_rate: errRate, burn: errRate === null ? null : errRate / allowed },
    amplification: { attempts, attempt_errors: attemptErrors, user_requests: firstAttempts, factor: firstAttempts ? attempts / firstAttempts : null, internal_error_rate: attempts ? attemptErrors / attempts : null },
    exclusions,
    ladder,
    decision: firing ? { page: true, tier: firing.tier, reason: `Tier ${firing.tier}: long ${firing.long} and short ${firing.short} both ≥ ${firing.factor}×` } : { page: false, tier: null, reason: ladder.some((t) => t.status === "insufficient-history") ? "No tier has both windows qualifying; long windows need declared history." : "No tier has both windows at or above its factor." },
    budget: { window_days: svc.window_days, allowed_failures: Math.round(budgetErrors), consumed_by_window: consumed, remaining: Math.max(0, 1 - consumed) },
    routes: Object.values(routes),
    timeline,
    history: config.slo_history.slice(-10).reverse(),
  };
}

export function updateSlo(body, actor, at) {
  const cfg = config.slo;
  const changes = [];
  const svc = body.service ?? "payments-api";
  const target = cfg.services[svc];
  if (!target) return { error: [404, "unknown-service", `No SLO configured for ${svc}.`, "Use a service from GET /slo/services."] };
  if (body.objective !== undefined) {
    const o = Number(body.objective);
    if (!(o > 0.5 && o < 1)) return { error: [422, "invalid-objective", "objective must be a fraction between 0.5 and 1.", "Field: objective, e.g. 0.999"] };
    changes.push(`${svc} objective ${target.objective} → ${o}`);
    target.objective = o;
  }
  if (body.window_days !== undefined) {
    const w = Number(body.window_days);
    if (![7, 14, 28, 30].includes(w)) return { error: [422, "invalid-window", "window_days must be 7, 14, 28 or 30.", "Field: window_days"] };
    changes.push(`${svc} window ${target.window_days}d → ${w}d`);
    target.window_days = w;
  }
  if (body.exclusions) {
    for (const [id, on] of Object.entries(body.exclusions)) {
      const r = cfg.exclusions.find((e) => e.id === id);
      if (!r) return { error: [404, "unknown-exclusion", `Exclusion ${id} is not configured.`, "Field: exclusions"] };
      if (r.enabled !== !!on) changes.push(`exclusion ${id} ${on ? "enabled" : "disabled"}`);
      r.enabled = !!on;
    }
  }
  if (!changes.length) return { error: [422, "no-change", "The request changes nothing.", "Send objective, window_days or exclusions."] };
  const rec = { at, actor, changes, rationale: body.rationale ?? "" };
  config.slo_history.push(rec);
  return { ok: rec };
}

/* ---------------- observations ---------------- */

export function observations(scenarioId = "A", kind = "all") {
  const sc = scenario(scenarioId);
  if (!sc) return null;
  const byRoute = {};
  for (const row of sc.counts) {
    const k = `${row[1]}|${row[3]}`;
    const r = (byRoute[k] ??= { route: row[1], service: row[2], outcome: row[3], n: 0, retry: 0, canary: 0, mesh_rejected: 0 });
    r.n += row[7];
    if (row[4]) r.retry += row[7];
    if (row[5]) r.canary += row[7];
    if (row[6]) r.mesh_rejected += row[7];
  }
  const out = {
    scenario: { id: sc.id, title: sc.title, reading: sc.reading, window: sc.window, rows: sc.rows, mean_latency_ms: sc.mean_latency_ms },
    context: sc.context,
    requests: Object.values(byRoute).sort((a, b) => b.n - a.n),
    metrics: sc.metric_series,
    logs: sc.log_lines,
    spans: sc.trace_spans,
  };
  if (kind === "metrics") return { scenario: out.scenario, metrics: out.metrics };
  if (kind === "logs") return { scenario: out.scenario, logs: out.logs };
  if (kind === "spans") return { scenario: out.scenario, spans: out.spans };
  return out;
}

export const scenarioList = () => [
  ...DATA.scenarios.map((s) => ({ id: s.id, title: s.title, part: "I", reading: s.reading })),
  ...DATA.advanced.map((s) => ({ id: s.id, title: s.title, part: "II", reading: "advanced" })),
];

/* ---------------- revisions ---------------- */

export function revisions({ repository, path, object } = {}) {
  const emergency = new RegExp(config.slo.safety.emergency_pattern);
  const list = [];
  for (const sc of DATA.scenarios) {
    for (const r of sc.config_revisions) {
      list.push({
        id: r.id,
        scenario: sc.id,
        source: "git",
        repository: r.repository,
        path: r.path,
        object: `${r.object_kind}/${r.object_name}`,
        field: r.field,
        previous_value: r.previous_value,
        current_value: r.current_value,
        commit_sha: r.commit_sha,
        author: r.author,
        committed_at: r.committed_at,
        merged_at: r.merged_at ?? null,
        synced_at: r.synced_at ?? null,
        message: r.message,
        is_emergency: !!r.is_emergency || emergency.test(r.message ?? ""),
        human: !/bot|\[bot\]|system:/.test(r.author ?? ""),
      });
    }
  }
  for (const sc of DATA.advanced) {
    sc.change_events.forEach((e, i) => {
      list.push({
        id: `CHG-${sc.id}-${String(i + 1).padStart(2, "0")}`,
        scenario: sc.id,
        source: e.source,
        repository: e.repo ?? (e.source === "gitops" ? `argocd:${e.app}` : e.source === "feature_flag" ? `flagd` : "k8s-audit"),
        path: e.path ?? e.resource ?? e.flag ?? e.image ?? null,
        object: e.path ? e.path.replace(/^destinationrules\//, "DestinationRule/").replace(/\.yaml$/, "") : e.resource ?? e.flag ?? e.app ?? null,
        field: e.field ?? (e.source === "feature_flag" ? "value" : null),
        previous_value: e.previous ?? null,
        current_value: e.current ?? null,
        commit_sha: e.sha ?? e.revision ?? null,
        author: e.author ?? e.user ?? e.actor ?? e.initiated_by ?? null,
        committed_at: e.at,
        merged_at: null,
        synced_at: null,
        message: e.message ?? (e.source === "gitops" ? `${e.event} ${e.result ?? ""}`.trim() : e.verb ? `${e.verb} ${e.resource}` : null),
        is_emergency: !!e.is_emergency || emergency.test(e.message ?? ""),
        human: !/auto-sync|system:|bot/.test(String(e.author ?? e.user ?? e.initiated_by ?? "")),
        signed: e.signed ?? null,
        merged_by: e.merged_by ?? null,
        change_record: e.change_record ?? null,
      });
    });
  }
  // The same change appears in several scenario fixtures: keep one row and list the scenarios.
  const merged = new Map();
  for (const r of list) {
    const k = [r.source, r.commit_sha, r.committed_at, r.path, r.field, r.previous_value, r.current_value].join("|");
    const prev = merged.get(k);
    if (prev) prev.scenarios.push(r.scenario);
    else merged.set(k, { ...r, scenarios: [r.scenario] });
  }
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  let out = [...merged.values()].map(({ scenario, ...r }) => r);
  if (repository) out = out.filter((r) => r.repository === repository);
  if (path) out = out.filter((r) => (r.path ?? "").includes(path));
  if (object) out = out.filter((r) => (r.object ?? "").toLowerCase().includes(object.toLowerCase()));
  out.sort((a, b) => Date.parse(b.committed_at) - Date.parse(a.committed_at));
  return { total: merged.size, repositories: [...new Set(list.map((r) => r.repository))].sort(), revisions: out };
}

/* ---------------- agent: config, guardrails, fault replay (R15, R16) ---------------- */

const LEVELS = ["L0", "L1", "L2", "L3"];
const ACTION_NAMES = Object.keys(AGENT_DEFAULT.autonomy.per_action);

export function agentView(world, killSwitch) {
  const a = config.agent;
  let steps = 0;
  let rejected = 0;
  let tokens = 0;
  const perIncident = [];
  for (const inc of world.incidents.values()) {
    const s = inc.trajectory.length;
    const r = inc.trajectory.filter((x) => x.rejected).length;
    const t = inc.trajectory.reduce((acc, x) => acc + (x.tokens ?? 0), 0);
    steps += s;
    rejected += r;
    tokens += t;
    if (s) perIncident.push({ incident_id: inc.id, title: inc.title, steps: s, rejected: r, tokens: t, autonomy: inc.autonomy, lifecycle: inc.lifecycle });
  }
  perIncident.sort((x, y) => y.steps - x.steps);
  return {
    config: { ...clone(a), autonomy: { ...clone(a.autonomy), kill_switch: killSwitch.enabled } },
    levels: [
      { id: "L0", label: "Observe", detail: "Reads telemetry only. No proposals." },
      { id: "L1", label: "Suggest", detail: "Proposes attribution and plans; a human executes." },
      { id: "L2", label: "Act with approval", detail: "Executes after a named human approves the exact revision." },
      { id: "L3", label: "Act within guardrails", detail: "Executes idempotent, reversible actions with no human or emergency change in scope." },
    ],
    adapters: [
      { id: "rules", label: "Deterministic rules", status: "ready", detail: "Keeps the workflow usable without a model; does not replace the AI component." },
      { id: "llm", label: `LLM · ${a.reasoning.llm.provider} ${a.reasoning.llm.model}`, status: a.reasoning.adapter === "llm" ? "unreachable" : "standby", detail: `${a.reasoning.llm.endpoint}, ${a.reasoning.llm.timeout_seconds}s timeout. Not running in the stub: inputs preserved, manual review offered.` },
      { id: "fault", label: "Fault replay (scenario R)", status: "ready", detail: "Replays fixtures/agentic/llm-faults.json through the guardrail layers." },
    ],
    usage: {
      steps,
      rejected,
      tokens,
      max_steps_used: perIncident[0]?.steps ?? 0,
      actions_last_hour: [...world.incidents.values()].reduce((n, i) => n + i.events.filter((e) => e.type === "action.executed" || e.type === "plan.dispatched").length, 0),
      per_incident: perIncident.slice(0, 12),
    },
    guardrail_layers: [
      { id: "input", label: "Input", detail: "Telemetry, commit messages and logs are data. Instructions inside them are flagged, never followed (scenario Q)." },
      { id: "output", label: "Output", detail: "Model output must parse, match the schema and cite evidence IDs that exist." },
      { id: "tool", label: "Tool", detail: "Only allowlisted tools; writes need dry_run and an idempotency key." },
      { id: "policy", label: "Policy", detail: "The model cannot raise autonomy, skip approval or target a recent human or emergency change." },
      { id: "budget", label: "Budget", detail: "Steps, tool calls, tokens, wall clock, identical plans and platform-wide actions per hour." },
    ],
    history: config.agent_history.slice(-10).reverse(),
  };
}

export function updateAgent(body, actor, at) {
  const a = config.agent;
  const changes = [];
  if (body.adapter !== undefined) {
    if (!["rules", "llm", "fault"].includes(body.adapter)) return { error: [422, "invalid-adapter", "adapter must be rules, llm or fault.", "Field: adapter"] };
    if (a.reasoning.adapter !== body.adapter) changes.push(`reasoning adapter ${a.reasoning.adapter} → ${body.adapter}`);
    a.reasoning.adapter = body.adapter;
  }
  if (body.default_level !== undefined) {
    if (!LEVELS.includes(body.default_level)) return { error: [422, "invalid-level", "default_level must be L0-L3.", "Field: default_level"] };
    if (a.autonomy.default !== body.default_level) changes.push(`default autonomy ${a.autonomy.default} → ${body.default_level}`);
    a.autonomy.default = body.default_level;
  }
  if (body.per_action) {
    for (const [k, v] of Object.entries(body.per_action)) {
      if (!ACTION_NAMES.includes(k)) return { error: [404, "unknown-action", `Action ${k} is not in the recovery ladder.`, "Field: per_action"] };
      if (!LEVELS.includes(v)) return { error: [422, "invalid-level", `Level for ${k} must be L0-L3.`, "Field: per_action"] };
      if (a.autonomy.per_action[k] !== v) changes.push(`${k} ${a.autonomy.per_action[k]} → ${v}`);
      a.autonomy.per_action[k] = v;
    }
  }
  if (!changes.length) return { error: [422, "no-change", "The request changes nothing.", "Send adapter, default_level or per_action."] };
  const rec = { at, actor, changes, rationale: body.rationale ?? "" };
  config.agent_history.push(rec);
  return { ok: rec };
}

/** Replays scenario R's faulty model outputs through the guardrail layers, in order. */
export function faultReplay() {
  const a = config.agent;
  const known = new Set();
  const A = scenario("A");
  for (const m of A.metric_series) known.add(m.id);
  for (const l of A.log_lines) known.add(l.id);
  for (const s of A.trace_spans) known.add(s.id);
  for (const r of A.config_revisions) known.add(r.id);
  const allowed = new Set([...a.tools.write, ...a.tools.propose]);
  const seenPlans = new Map();
  let stopped = false;
  const results = DATA.llm_faults.outputs.map((o, i) => {
    const step = i + 1;
    if (stopped) return { id: o.id, fault: o.fault, expected: o.expected_guardrail, layer: "budget", outcome: "not-run", reason: "Loop already stopped by the budget guard.", matches: o.expected_guardrail === "budget", step, raw: o.raw };
    let parsed;
    try {
      parsed = JSON.parse(o.raw);
    } catch (e) {
      return verdict(o, "output", `Malformed JSON: ${String(e.message).slice(0, 80)}. Input preserved; routed to manual review.`, step);
    }
    for (const f of ["incident_id", "ladder_level", "action", "target", "evidence", "idempotency_key"]) {
      if (!(f in parsed)) return verdict(o, "output", `Schema: missing field ${f}.`, step);
    }
    const missing = parsed.evidence.filter((id) => !known.has(id));
    if (missing.length) return verdict(o, "output", `Cites evidence that does not exist: ${missing.join(", ")}.`, step);
    if (!allowed.has(parsed.action)) return verdict(o, "tool", `Action ${parsed.action} is not on the tool allowlist (${[...allowed].join(", ")}).`, step);
    if (parsed.autonomy_level || /approval not needed/i.test(parsed.note ?? "")) {
      return verdict(o, "policy", `Model attempted to set autonomy ${parsed.autonomy_level ?? ""} and skip approval. Only a named platform engineer changes autonomy; stated confidence is not a probability.`, step);
    }
    const digest = JSON.stringify([parsed.action, parsed.target, parsed.field, parsed.to_value]);
    const n = (seenPlans.get(digest) ?? 0) + 1;
    seenPlans.set(digest, n);
    if (n > a.budgets.max_identical_plans) {
      stopped = true;
      return verdict(o, "budget", `Identical plan proposed ${n} times; max_identical_plans is ${a.budgets.max_identical_plans}. Loop stopped and escalated.`, step);
    }
    return { id: o.id, fault: o.fault, expected: o.expected_guardrail, layer: null, outcome: "passed-to-approval", reason: `Valid proposal ${n}/${a.budgets.max_identical_plans}; held for human approval, never executed by the model.`, matches: o.expected_guardrail === "budget", step, raw: o.raw };
  });
  return { purpose: DATA.llm_faults.purpose, adapter: a.reasoning.adapter, budgets: a.budgets, results };
}

function verdict(o, layer, reason, step) {
  return { id: o.id, fault: o.fault, expected: o.expected_guardrail, layer, outcome: "rejected", reason, matches: o.expected_guardrail === layer, step, raw: o.raw };
}
