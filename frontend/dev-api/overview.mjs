// Overview dashboard projection for the dev API stub.
//
// Incident-derived figures (counts, lifecycle split, guard outcomes, MTTA/MTTR,
// cause classes) are computed from the stub's incident projections. Traffic
// and error-rate time series are TEAM-GENERATED SIMULATIONS (deterministic,
// seeded) and are labelled `simulated: true` so every chart says so.

import { iso } from "./fixtures.mjs";

const NOW = Date.parse("2026-12-04T02:26:00Z"); // scenario "now" for the overview
const RANGES = {
  "1h": { bucketMin: 1, buckets: 60 },
  "6h": { bucketMin: 5, buckets: 72 },
  "24h": { bucketMin: 15, buckets: 96 },
  "72h": { bucketMin: 60, buckets: 72 },
};

// The service directory from pset_final (statement Section 3). Edge-path services
// carry the user-visible objective; off-path services carry an internal one.
export const SERVICES = [
  { id: "gateway-edge", journey: "Edge request path (SLI measured here)", objective: 0.999, share: 0.3 },
  { id: "payments-api", journey: "Payments API", objective: 0.999, share: 0.28 },
  { id: "ledger-service", journey: "Ledger core", objective: 0.999, share: 0.14 },
  { id: "kyc-service", journey: "Identity and KYC", objective: 0.999, share: 0.1 },
  { id: "fx-rates-service", journey: "FX rates", objective: 0.999, share: 0.08 },
  { id: "fx-rates-cache", journey: "FX rates cache (off edge path)", objective: 0.995, share: 0.04 },
  { id: "settlement-service", journey: "Settlement batch (off edge path)", objective: 0.995, share: 0.03 },
  { id: "notification-service", journey: "Notifications (best-effort)", objective: 0.99, share: 0.03 },
];

// Deterministic pseudo-random in [0,1)
function rand(seed) {
  let x = Math.sin(seed * 12.9898 + 78.233) * 43758.5453;
  return x - Math.floor(x);
}

// Incident windows that shape the simulated error-rate curve (minutes from 02:05Z).
const SHAPES = [
  { service: "payments-api", from: -5, to: 12, rate: 0.142 }, // A: 503 UO from the ledger pool
  { service: "payments-api", from: 12, to: 21, rate: 0.088 }, // M: retry storm after revert
  { service: "gateway-edge", from: -5, to: 21, rate: 0.0101 },
  { service: "ledger-service", from: -6, to: 21, rate: 0.011 },
  { service: "kyc-service", from: -6, to: 21, rate: 0.0032 },
  { service: "fx-rates-cache", from: -30, to: 21, rate: 0.021 },
  { service: "payments-api", from: -21, to: -5, rate: 0.019 },
];

function errorRateAt(service, ms) {
  const min = (ms - Date.parse("2026-12-04T02:05:00Z")) / 60000;
  let r = 0.0003 + rand(Math.floor(ms / 60000) + service.length * 31) * 0.0004;
  for (const s of SHAPES) if (s.service === service && min >= s.from && min < s.to) r = Math.max(r, s.rate);
  return r;
}

function volumeAt(ms, share) {
  const hour = new Date(ms).getUTCHours() + 6; // Dhaka local hour drives daily traffic shape
  const daily = 0.55 + 0.45 * Math.sin(((hour % 24) - 8) / 24 * Math.PI * 2) ** 2;
  return Math.round(6000 * share * daily * (0.92 + rand(Math.floor(ms / 60000)) * 0.16));
}

export function overview(world, { range, service }) {
  const R = RANGES[range] ?? RANGES["24h"];
  const rangeId = RANGES[range] ? range : "24h";
  const svcs = service ? SERVICES.filter((s) => s.id === service) : SERVICES;
  const start = NOW - R.bucketMin * R.buckets * 60000;

  // ---- simulated traffic series ----
  const series = [];
  let totalReq = 0;
  let totalFail = 0;
  for (let b = 0; b < R.buckets; b++) {
    const t0 = start + b * R.bucketMin * 60000;
    let req = 0;
    let fail = 0;
    for (const s of svcs) {
      for (let m = 0; m < R.bucketMin; m++) {
        const ms = t0 + m * 60000;
        const v = volumeAt(ms, s.share);
        req += v;
        fail += Math.round(v * errorRateAt(s.id, ms));
      }
    }
    // one deliberate collection gap in the simulated series (shown, never interpolated)
    const gap = rangeId !== "72h" && b === Math.floor(R.buckets * 0.4);
    series.push({ t: iso(t0), requests: gap ? null : req, failures: gap ? null : fail, error_rate: gap ? null : fail / req, covered: !gap });
    if (!gap) {
      totalReq += req;
      totalFail += fail;
    }
  }

  // ---- incident-derived figures ----
  const all = [...world.incidents.values()].filter((i) => !service || i.scope.service === service);
  const open = all.filter((i) => i.lifecycle !== "RESOLVED");
  const bySev = { "SEV-1": 0, "SEV-2": 0, "SEV-3": 0, "SEV-4": 0 };
  for (const i of open) if (i.severity) bySev[i.severity]++;

  const group = (i) => {
    if (i.lifecycle === "ESCALATED") return "escalated";
    if (i.lifecycle === "VERIFYING") return "verifying";
    if (i.lifecycle === "EXECUTING" || i.lifecycle === "PLANNING" || i.lifecycle === "ATTRIBUTING" || i.lifecycle === "DETECTED") return "agent";
    return "human";
  };
  const lifecycle = [
    { key: "human", label: "Waiting on a human decision", count: 0 },
    { key: "agent", label: "Agent working", count: 0 },
    { key: "verifying", label: "Verifying recovery", count: 0 },
    { key: "escalated", label: "Escalated", count: 0 },
  ];
  for (const i of open) lifecycle.find((l) => l.key === group(i)).count++;

  const causes = { configuration: 0, dependency: 0, workload: 0, abstained: 0 };
  for (const i of open) {
    const lead = i.findings.candidates.find((c) => c.id === i.findings.proposal.leading_id);
    if (!lead) causes.abstained++;
    else causes[lead.kind === "evidence-gap" ? "abstained" : lead.kind]++;
  }

  const guardCounts = {};
  for (const i of all) {
    for (const pl of [i.plan, i.next_plan].filter(Boolean)) {
      for (const g of pl.guards) if (g.outcome === "hold" || g.outcome === "refuse") guardCounts[g.name] = (guardCounts[g.name] ?? 0) + 1;
    }
  }
  const GUARD_ORDER = ["human-recency", "emergency", "self-heal-ownership", "sync-window", "idempotency", "blast-radius", "autonomy", "approval"];
  const guards = GUARD_ORDER.map((name) => ({ name, count: guardCounts[name] ?? 0 }));

  let steps = 0;
  let rejected = 0;
  let tokens = 0;
  for (const i of all) for (const s of i.trajectory) {
    steps++;
    if (s.rejected) rejected++;
    tokens += s.tokens ?? 0;
  }

  // MTTA: detection → first human event. MTTR: detection → human closure (resolved only).
  const ack = [];
  const res = [];
  for (const i of all) {
    const det = i.events.find((e) => e.type === "incident.detected");
    if (!det) continue;
    const human = i.events.find((e) => e.actor.kind === "human" && Date.parse(e.at) >= Date.parse(det.at));
    if (human) ack.push((Date.parse(human.at) - Date.parse(det.at)) / 60000);
    const closed = i.events.find((e) => e.type === "incident.closed");
    if (closed) res.push((Date.parse(closed.at) - Date.parse(det.at)) / 60000);
  }
  const mean = (a) => (a.length ? Math.round((a.reduce((x, y) => x + y, 0) / a.length) * 10) / 10 : null);

  const needsHuman = open.filter((i) => group(i) === "human" || group(i) === "escalated");
  const queue = needsHuman
    .sort((a, b) => (a.severity ?? "Z").localeCompare(b.severity ?? "Z"))
    .slice(0, 6)
    .map((i) => ({ id: i.id, title: i.title, severity: i.severity, lifecycle: i.lifecycle, next_decision: i.next_decision, held: i.held, service: i.scope.service }));

  // Per-service SLO budget (simulated rolling balances, consistent with incident impact).
  const slos = svcs.map((s, k) => {
    const sparkline = [];
    let fails = 0;
    let reqs = 0;
    for (let b = Math.max(0, R.buckets - 24); b < R.buckets; b++) {
      const t0 = start + b * R.bucketMin * 60000;
      const v = volumeAt(t0, s.share) * R.bucketMin;
      const r = errorRateAt(s.id, t0);
      sparkline.push(Math.round(r * 100000) / 100000);
      fails += v * r;
      reqs += v;
    }
    const rate = fails / reqs;
    const burn = rate / (1 - s.objective);
    const remaining = Math.max(0, Math.min(1, 0.97 - k * 0.04 - Math.min(0.6, burn * 0.012)));
    const status = remaining < 0.25 || burn >= 14.4 ? "critical" : remaining < 0.5 || burn >= 6 ? "serious" : burn >= 1 ? "warning" : "good";
    return { service: s.id, journey: s.journey, objective: s.objective, budget_remaining: Math.round(remaining * 1000) / 1000, burn_rate: Math.round(burn * 100) / 100, status, sparkline };
  });

  return {
    range: rangeId,
    service: service || null,
    observed_at: iso(NOW),
    window: { start: iso(start), end: iso(NOW) },
    bucket_minutes: R.bucketMin,
    source_profile: "team-generated",
    simulated_series: true,
    kpis: {
      success_rate: totalReq ? 1 - totalFail / totalReq : null,
      requests: totalReq,
      failures: totalFail,
      open_incidents: open.length,
      by_severity: bySev,
      needs_human: needsHuman.length,
      escalated: open.filter((i) => i.lifecycle === "ESCALATED").length,
      resolved: all.length - open.length,
      mtta_min: mean(ack),
      mttr_min: mean(res),
      mtta_n: ack.length,
      mttr_n: res.length,
      agent_steps: steps,
      agent_rejected: rejected,
      agent_tokens: tokens,
      kill_switch: false,
    },
    series,
    lifecycle,
    causes: Object.entries(causes).map(([key, count]) => ({ key, count })),
    guards,
    slos,
    queue,
    services: SERVICES.map((s) => s.id),
  };
}
