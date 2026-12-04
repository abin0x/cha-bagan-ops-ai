// Incidents from a terminal: run a real-world scenario, run a blind drill, revert a change.
//
//   node simulator/fault.mjs list                     the scenarios and what each one models
//   node simulator/fault.mjs pool-cap                 run a scenario (any id from "list")
//   node simulator/fault.mjs drill                    blind drill: a random scenario starts at an unknown time
//   node simulator/fault.mjs drill bad-canary         blind drill with a chosen scenario
//   node simulator/fault.mjs reveal                   show the drill's answer and score
//   node simulator/fault.mjs end                      end the drill and restore everything
//   node simulator/fault.mjs changes                  the change feed, newest first
//   node simulator/fault.mjs revert <change-id>       revert one change (like merging a revert PR)
//   node simulator/fault.mjs restore                  every value back to where it started
//   node simulator/fault.mjs set maxConnections 50    commit one value directly
//   node simulator/fault.mjs status                   config, pods, last 60 s

const TARGET = (process.env.SIM_TARGET ?? "http://127.0.0.1:18080").replace(/\/$/, "");
const [cmd, arg, value] = process.argv.slice(2);
const call = async (path, body) => {
  const res = await fetch(`${TARGET}${path}`, body === undefined ? {} : { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  const out = await res.json();
  if (!res.ok) { console.error("refused:", out); process.exitCode = 1; return null; }
  return out;
};
const time = (iso) => (iso ? iso.slice(11, 19) : "–");

async function main() {
  if (!cmd || cmd === "help" || cmd === "--help") {
    console.log("usage: fault.mjs list | <scenario> | drill [scenario] | reveal | end | changes | revert <id> | restore | set <knob> <value> | status");
    return;
  }
  const s = await call("/state");
  if (!s) return;
  if (cmd === "list") {
    for (const x of s.scenarios) console.log(`${x.id.padEnd(15)} ${x.kind.padEnd(24)} ${x.title}\n${"".padEnd(16)}${x.pattern}\n`);
    return;
  }
  if (cmd === "status") {
    const r = s.last_60s;
    console.log("config  ", s.config);
    console.log("pending ", s.pending.length ? s.pending : "none");
    console.log(`last 60s ${r.total} payments: ${r.failed} failed (5xx), ${r.limited} rate-limited (429), ${r.declined} declined; p95 ${s.p95_ms ?? "–"} ms`);
    console.log("ledger  ", s.ledger.pods.map((p) => `${p.name} ${p.ready ? "ready" : p.reason} restarts=${p.restarts}`).join("\n         "));
    console.log("drill   ", s.drill.status, s.drill.id ?? "");
    return;
  }
  if (cmd === "changes") {
    for (const c of s.changes) console.log(`${c.id}  ${time(c.committed_at)}  ${c.via.padEnd(5)} ${c.object}  ${c.field}  ${c.previous} → ${c.value}${c.reverted_by ? "  (reverted)" : ""}${c.revert_of ? "  (revert)" : ""}\n${"".padEnd(23)}"${c.message}" · ${c.author}`);
    return;
  }
  if (cmd === "revert") {
    const out = await call(`/changes/${arg}/revert`, {});
    if (out) console.log(`committed ${out.id}: ${out.message}`);
    return;
  }
  if (cmd === "restore") {
    const out = await call("/restore", {});
    if (out) console.log(out.changes.length ? out.changes.map((c) => `committed ${c.id}  ${c.field}  ${c.previous} → ${c.value}`).join("\n") : "configuration already at its starting values; dependencies restored");
    return;
  }
  if (cmd === "drill") {
    const out = await call("/drill", { action: "start", scenario: arg });
    if (out) console.log(`${out.id} armed. An incident starts within 20-60 s; the cause is hidden. Reveal with: node simulator/fault.mjs reveal`);
    return;
  }
  if (cmd === "reveal") {
    const out = await call("/drill", { action: "reveal" });
    if (!out) return;
    const r = out.report;
    if (!r) { console.log("revealed before the incident started"); return; }
    console.log(`${out.id}: ${r.scenario.title} (${r.scenario.kind})\n${r.scenario.pattern}\n`);
    console.log(`expected: ${r.scenario.expect}`);
    console.log(`cause in the change feed: ${r.root.join(", ") || "none (outside the platform)"}; distractions: ${r.distractors.join(", ") || "none"}`);
    console.log(`time to impact ${r.time_to_impact_s ?? "–"} s, time to recover ${r.time_to_recover_s ?? "–"} s, reverts right ${r.right_reverts} / wrong ${r.wrong_reverts}`);
    return;
  }
  if (cmd === "end") {
    if (await call("/drill", { action: "end" })) console.log("drill ended, everything restored");
    return;
  }
  if (cmd === "set") {
    const numeric = Number(value);
    const out = await call("/faults", { knob: arg, value: Number.isFinite(numeric) ? numeric : value });
    if (out) for (const c of out.changes) console.log(c.unchanged ? `${c.knob} is already ${c.value}` : c.dependency ? `${c.knob} → ${c.value} (dependency, no change event)` : `committed ${c.id}  ${c.field}  ${c.previous} → ${c.value}`);
    return;
  }
  const out = await call("/scenarios", { id: cmd });
  if (out) {
    const x = s.scenarios.find((y) => y.id === out.id);
    console.log(`started ${x.title}\n${x.pattern}\nexpected: ${x.expect}\nfix: ${x.fix}`);
  }
}

main().catch((e) => {
  console.error(`cannot reach ${TARGET}: ${e.message}. Start it with: node simulator/payments.mjs`);
  process.exitCode = 1;
});
