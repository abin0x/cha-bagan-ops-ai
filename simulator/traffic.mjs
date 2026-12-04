// Traffic generator: synthetic card payments against the simulated payments-api.
//
//   node simulator/traffic.mjs                     → 100 payments/second until Ctrl+C
//   node simulator/traffic.mjs --rps 200 --duration 120 --target http://127.0.0.1:18080
//
// Arrivals are Poisson (random gaps, like real customers), amounts and merchants vary.
// Prints one line per second: sent, succeeded, failed, failure rate, p95 latency.

import { Agent, request } from "node:http";

const arg = (name, fallback) => {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
};
const RPS = Number(arg("rps", process.env.SIM_RPS ?? 100));
const DURATION = Number(arg("duration", 0)); // seconds; 0 = until stopped
const TARGET = new URL(arg("target", process.env.SIM_TARGET ?? "http://127.0.0.1:18080"));
const agent = new Agent({ keepAlive: true, maxSockets: 1024 });
const MERCHANTS = ["M-1001", "M-1002", "M-1007", "M-1010", "M-1024", "M-1033"];

let second = { sent: 0, ok: 0, failed: 0, errors: 0, ms: [] };
const total = { sent: 0, ok: 0, failed: 0, errors: 0 };

function pay() {
  const body = JSON.stringify({ amount: 50 + Math.round(Math.random() * 4950), currency: "BDT", merchant: MERCHANTS[Math.floor(Math.random() * MERCHANTS.length)] });
  const started = Date.now();
  const s = second;
  s.sent += 1;
  total.sent += 1;
  const req = request(
    { host: TARGET.hostname, port: TARGET.port || 80, path: "/v1/payments/charge", method: "POST", agent, headers: { "content-type": "application/json", "content-length": Buffer.byteLength(body) }, timeout: 10000 },
    (res) => {
      res.resume();
      res.on("end", () => {
        s.ms.push(Date.now() - started);
        if (res.statusCode === 200) { s.ok += 1; total.ok += 1; } else { s.failed += 1; total.failed += 1; }
      });
    },
  );
  req.on("error", () => { s.errors += 1; total.errors += 1; });
  req.on("timeout", () => req.destroy());
  req.end(body);
}

// Poisson arrivals: exponential gaps between payments, scheduled against the real clock
// (timers on some systems fire only every ~16 ms, so every arrival that is due is sent).
let next = performance.now();
const gap = () => (-Math.log(1 - Math.random()) * 1000) / RPS;
const tick = setInterval(() => { const now = performance.now(); while (next <= now) { pay(); next += gap(); } }, 5);

const started = Date.now();
const report = setInterval(() => {
  const s = second;
  second = { sent: 0, ok: 0, failed: 0, errors: 0, ms: [] };
  const done = s.ok + s.failed;
  const p95 = s.ms.length ? s.ms.sort((a, b) => a - b)[Math.floor(s.ms.length * 0.95)] : null;
  const rate = done ? ((s.failed / done) * 100).toFixed(1) : "-";
  const bar = done ? "█".repeat(Math.round((s.failed / done) * 30)).padEnd(30, "·") : "".padEnd(30, "·");
  console.log(`${new Date().toISOString().slice(11, 19)}  sent ${String(s.sent).padStart(4)}  ok ${String(s.ok).padStart(4)}  failed ${String(s.failed).padStart(4)}  ${String(rate).padStart(5)}%  ${bar}  p95 ${p95 ?? "-"} ms${s.errors ? `  (${s.errors} connection errors: is the service running?)` : ""}`);
  if (DURATION && Date.now() - started >= DURATION * 1000) stop();
}, 1000);

function stop() {
  clearInterval(tick);
  clearInterval(report);
  const done = total.ok + total.failed;
  console.log(`\nTotal: ${total.sent} sent, ${total.ok} succeeded, ${total.failed} failed${done ? ` (${((total.failed / done) * 100).toFixed(2)}%)` : ""}${total.errors ? `, ${total.errors} connection errors` : ""}`);
  setTimeout(() => process.exit(0), 200);
}
process.on("SIGINT", stop);
console.log(`Sending ~${RPS} payments/s to ${TARGET.origin}${DURATION ? ` for ${DURATION}s` : " (Ctrl+C to stop)"}`);
