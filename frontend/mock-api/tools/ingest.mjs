// Ingest the organiser fixtures (github.com/LotifurShabbir/pset_final) into one
// compact file the stub serves from. Run:
//   node mock-api/tools/ingest.mjs <path-to-pset_final> [out=mock-api/data/fixtures.json]
// Request observations are aggregated (30 s buckets × route × outcome × attempt
// class × canary × mesh_rejected) so the SLO can be recomputed from stored
// counts whenever configuration changes, without re-ingesting.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const root = process.argv[2];
const out = process.argv[3] ?? new URL("../data/fixtures.json", import.meta.url);
if (!root) {
  console.error("usage: node mock-api/tools/ingest.mjs <pset_final dir> [out]");
  process.exit(2);
}
const read = (p) => JSON.parse(readFileSync(join(root, p), "utf8"));

const scenarios = [];
for (const id of "ABCDEFGH") {
  const f = read(`fixtures/corrected/scenario-${id}.compact.json`);
  const cols = f.request_observations.columns;
  const ix = Object.fromEntries(cols.map((c, i) => [c, i]));
  const agg = new Map();
  let latencySum = 0;
  for (const r of f.request_observations.rows) {
    const bucket = Math.floor(r[ix.timestamp] / 30);
    const key = [bucket, r[ix.route], r[ix.service], r[ix.outcome], r[ix.attempt_number] > 1 ? 1 : 0, r[ix.is_canary] ? 1 : 0, r[ix.mesh_rejected] ? 1 : 0].join("|");
    agg.set(key, (agg.get(key) ?? 0) + 1);
    latencySum += r[ix.latency_ms] ?? 0;
  }
  const counts = [...agg.entries()].map(([k, n]) => {
    const [b, route, service, outcome, retry, canary, mesh] = k.split("|");
    return [Number(b), route, service, outcome, Number(retry), Number(canary), Number(mesh), n];
  });
  scenarios.push({
    id,
    title: f.title,
    reading: f.reading,
    corrections: f.corrections ?? [],
    window: f.window,
    context: f.context,
    rows: f.request_observations.rows.length,
    mean_latency_ms: Math.round(latencySum / f.request_observations.rows.length),
    counts_columns: ["bucket30s", "route", "service", "outcome", "retry", "canary", "mesh_rejected", "n"],
    counts,
    metric_series: f.metric_series,
    log_lines: f.log_lines,
    trace_spans: f.trace_spans,
    config_revisions: f.config_revisions,
  });
}

const advanced = [];
for (const id of "IJKLMNOPQ") {
  const f = read(`fixtures/advanced/scenario-${id}.json`);
  advanced.push({ id, title: f.title, notes: f.notes ?? null, context: f.context, change_events: f.change_events });
}

const faults = read("fixtures/agentic/llm-faults.json");
const index = read("fixtures/corrected/index.json");

writeFileSync(out, JSON.stringify({ source: "github.com/LotifurShabbir/pset_final", seed: index.seed ?? null, scenarios, advanced, llm_faults: faults }));
console.log(`wrote ${scenarios.length} corrected + ${advanced.length} advanced scenarios, ${faults.outputs.length} LLM fault outputs`);
