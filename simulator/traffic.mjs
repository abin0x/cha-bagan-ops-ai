// Traffic generator: synthetic payments against the simulated payments-api.
//
//   node simulator/traffic.mjs                     → 100 payments/second until Ctrl+C
//   node simulator/traffic.mjs --rps 200 --duration 120 --target http://127.0.0.1:18080
//
// Arrivals are Poisson (random gaps, like real customers). Every payment is drawn fresh from
// random-payment.mjs: its own customer, merchant, amount, method, city and idempotency key.
// Prints one line per second: sent, succeeded, declined (customer side), failed (platform), p95.
// The control page has the same generator built in (Start traffic).

import { Agent, request } from "node:http";
import { randomPayment } from "./random-payment.mjs";

const arg = (name, fallback) => {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
};
const RPS = Number(arg("rps", process.env.SIM_RPS ?? 100));
const DURATION = Number(arg("duration", 0)); // seconds; 0 = until stopped
const PROFILE = arg("profile", "steady"); // steady | realistic
const T0 = Date.now();
let noise = 1, spike = null;
setInterval(() => {
  noise += (1 - noise) * 0.2 + (Math.random() - 0.5) * 0.08;
  if (spike && Date.now() > spike.to) spike = null;
  if (PROFILE === "realistic" && !spike && Math.random() < 1 / 150) spike = { factor: 1.5 + Math.random() * 0.6, to: Date.now() + 15000 + Math.random() * 20000 };
}, 1000).unref();
/** Steady, or a compressed 10-minute day with noise and occasional flash-sale spikes. */
const rate = () => {
  if (PROFILE !== "realistic") return RPS;
  const cycle = ((Date.now() - T0) / 600_000) * 2 * Math.PI;
  return Math.max(0.5, RPS * (1 + 0.22 * Math.sin(cycle) + 0.06 * Math.sin(cycle * 7.3)) * noise * (spike?.factor ?? 1));
};
const TARGET = new URL(arg("target", process.env.SIM_TARGET ?? "http://127.0.0.1:18080"));
const agent = new Agent({ keepAlive: true, maxSockets: 1024 });

const fresh = () => ({ sent: 0, ok: 0, declined: 0, limited: 0, failed: 0, errors: 0, ms: [] });
let second = fresh();
const total = fresh();

function pay() {
  const body = JSON.stringify(randomPayment());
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
        const key = res.statusCode === 200 ? "ok" : res.statusCode === 402 ? "declined" : res.statusCode === 429 ? "limited" : "failed";
        s[key] += 1;
        total[key] += 1;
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
const gap = () => (-Math.log(1 - Math.random()) * 1000) / rate();
const tick = setInterval(() => { const now = performance.now(); while (next <= now) { pay(); next += gap(); } }, 5);

const pad = (n, w = 4) => String(n).padStart(w);
const started = Date.now();
const report = setInterval(() => {
  const s = second;
  second = fresh();
  const done = s.ok + s.declined + s.limited + s.failed;
  const p95 = s.ms.length ? s.ms.sort((a, b) => a - b)[Math.floor(s.ms.length * 0.95)] : null;
  const rate = done ? ((s.failed / done) * 100).toFixed(1) : "-";
  const bar = done ? "█".repeat(Math.round((s.failed / done) * 30)).padEnd(30, "·") : "".padEnd(30, "·");
  console.log(`${new Date().toISOString().slice(11, 19)}  sent ${pad(s.sent)}  ok ${pad(s.ok)}  declined ${pad(s.declined, 3)}  429 ${pad(s.limited, 3)}  failed ${pad(s.failed)}  ${pad(rate, 5)}%  ${bar}  p95 ${p95 ?? "-"} ms${s.errors ? `  (${s.errors} connection errors: is the service running?)` : ""}`);
  if (DURATION && Date.now() - started >= DURATION * 1000) stop();
}, 1000);

function stop() {
  clearInterval(tick);
  clearInterval(report);
  const done = total.ok + total.declined + total.limited + total.failed;
  const share = done ? ` (${((total.failed / done) * 100).toFixed(2)}% failed)` : "";
  console.log(`\nTotal: ${total.sent} sent, ${total.ok} succeeded, ${total.declined} declined, ${total.limited} rate-limited, ${total.failed} failed${share}${total.errors ? `, ${total.errors} connection errors` : ""}`);
  setTimeout(() => process.exit(0), 200);
}
process.on("SIGINT", stop);
console.log(`Sending ~${RPS} random payments/s${PROFILE === "realistic" ? " on average (realistic day)" : ""} to ${TARGET.origin}${DURATION ? ` for ${DURATION}s` : " (Ctrl+C to stop)"}`);
