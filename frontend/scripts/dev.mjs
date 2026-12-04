// One command for local work: the mock API (backend contracts, dummy data) and the web app.
// Point the console at the real backend instead with: CHABAGAN_API_ORIGIN=http://localhost:8080 npm run dev:web
import { spawn } from "node:child_process";

const procs = [
  ["mock-api", process.execPath, ["mock-api/server.mjs"], { DEV_API_PORT: process.env.DEV_API_PORT ?? "8000" }],
  ["web", process.execPath, ["node_modules/next/dist/bin/next", "dev", "-p", process.env.PORT ?? "3000"], {}],
];

const children = procs.map(([name, cmd, args, env]) => {
  const child = spawn(cmd, args, { env: { ...process.env, ...env }, stdio: ["ignore", "pipe", "pipe"] });
  const tag = `[${name}] `;
  child.stdout.on("data", (d) => process.stdout.write(String(d).replace(/^(?=.)/gm, tag)));
  child.stderr.on("data", (d) => process.stderr.write(String(d).replace(/^(?=.)/gm, tag)));
  child.on("exit", (code) => {
    console.log(`${tag}exited (${code ?? "signal"})`);
    stop(code ?? 0);
  });
  return child;
});

function stop(code) {
  for (const c of children) if (!c.killed) c.kill();
  process.exit(code);
}
process.on("SIGINT", () => stop(0));
process.on("SIGTERM", () => stop(0));
