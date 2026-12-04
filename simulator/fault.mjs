// Fault injection: commit a configuration change to the simulated mesh. Like a real GitOps change it is
// recorded as a Git commit at once and applied after the sync delay; both land in the change feed.
//
//   node simulator/fault.mjs pool-cap          maxConnections 200 → 20 and http1MaxPendingRequests 1024 → 10 (scenario A)
//   node simulator/fault.mjs retries           retries.attempts 0 → 2 (retry amplification, with ledger errors)
//   node simulator/fault.mjs ledger-errors     ledger-service itself fails 30% of calls (dependency, no config cause)
//   node simulator/fault.mjs ledger-slow       ledger latency 240 → 600 ms (latency SLO)
//   node simulator/fault.mjs restore           every knob back to its starting value (the fix)
//   node simulator/fault.mjs set maxConnections 50     any single knob
//   node simulator/fault.mjs status            current config, pending changes, last 60 s

const TARGET = (process.env.SIM_TARGET ?? "http://127.0.0.1:18080").replace(/\/$/, "");
const [cmd, knob, value] = process.argv.slice(2);

async function main() {
  if (!cmd || cmd === "help" || cmd === "--help") {
    console.log("usage: fault.mjs pool-cap | retries | ledger-errors | ledger-slow | restore | set <knob> <value> | status");
    return;
  }
  if (cmd === "status") {
    const s = await (await fetch(`${TARGET}/state`)).json();
    const r = s.last_60s;
    console.log("config  ", s.config);
    console.log("pending ", s.pending.length ? s.pending : "none");
    console.log(`last 60s ${r.total} payments, ${r.failed} failed${r.failure_rate !== null ? ` (${(r.failure_rate * 100).toFixed(2)}%)` : ""}`);
    console.log("pool    ", s.pool, " telemetry", s.telemetry);
    return;
  }
  const body = cmd === "set" ? { knob, value: Number(value) } : { preset: cmd };
  const res = await fetch(`${TARGET}/faults`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  const out = await res.json();
  if (!res.ok) {
    console.error("refused:", out);
    process.exitCode = 1;
    return;
  }
  for (const c of out.changes) {
    if (c.unchanged) console.log(`${c.knob} is already ${c.value}`);
    else console.log(`committed ${c.id}  ${c.field}  ${c.previous} → ${c.value}  (commit ${c.commit_sha}, applies ${c.applies_at})`);
  }
}

main().catch((e) => {
  console.error(`cannot reach ${TARGET}: ${e.message}. Start it with: node simulator/payments.mjs`);
  process.exitCode = 1;
});
