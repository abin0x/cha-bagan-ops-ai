import { spawn } from "node:child_process";
import { mkdir, readFile, rm } from "node:fs/promises";
import { createServer, request } from "node:http";
import path from "node:path";

const working = path.resolve(".test-adapter");
const seed = path.join(working, "seed.json");
const database = path.join(working, "store.sqlite3");
const python = process.env.CHA_TEST_PYTHON ?? path.join(".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const shared = { ...process.env, CHA_TEST_SEED: seed, CHA_TEST_DATABASE: database };
const children = new Set();
const publicPort = 8910;
const apiPorts = [8911, 8912];
const pidFiles = ["primary.pid", "secondary.pid"].map((name) => path.join(working, name));
const nextPort = 8913;
let gateway;
let nextReplica = 0;
let ownsStore = false;
let stopping = false;

function launch(executable, args, env = shared) {
  const child = spawn(executable, args, { env, stdio: "inherit", windowsHide: true });
  children.add(child);
  child.once("exit", () => children.delete(child));
  child.on("error", (error) => { console.error(error.message); shutdown(1); });
  return child;
}

function run(executable, args) {
  const child = launch(executable, args);
  return new Promise((resolve, reject) => {
    child.once("exit", (code) => code === 0 ? resolve() : reject(new Error(`${executable} exited with code ${code}`)));
    child.once("error", reject);
  });
}

async function shutdown(code) {
  if (stopping) return;
  stopping = true;
  gateway?.close();
  gateway?.closeAllConnections();
  for (const file of ownsStore ? pidFiles : []) {
    const pid = Number(await readFile(file, "utf8").catch(() => ""));
    if (pid > 0) {
      try { process.kill(pid); } catch (error) { if (error.code !== "ESRCH") console.error(error.message); }
    }
  }
  for (const child of children) child.kill();
  if (process.connected) process.disconnect();
  process.exitCode = code;
}

function checkPort(port) {
  return new Promise((resolve, reject) => {
    const probe = createServer();
    probe.once("error", () => reject(new Error(`Acceptance port ${port} is already in use.`)));
    probe.listen(port, "127.0.0.1", () => probe.close(resolve));
  });
}

function proxy(incoming, outgoing) {
  const address = new URL(incoming.url ?? "/", `http://127.0.0.1:${publicPort}`);
  const api = address.pathname === "/api" || address.pathname.startsWith("/api/");
  const ports = api ? [apiPorts[nextReplica], apiPorts[1 - nextReplica]] : [nextPort];
  if (api) nextReplica = 1 - nextReplica;
  const destination = `${api ? address.pathname.slice(4) || "/" : address.pathname}${address.search}`;
  const body = [];
  incoming.on("data", (chunk) => body.push(chunk));
  incoming.once("end", () => {
    function forward(index) {
      const upstream = request({ hostname: "127.0.0.1", port: ports[index], path: destination, method: incoming.method, headers: incoming.headers }, (response) => {
        outgoing.writeHead(response.statusCode ?? 502, response.headers);
        response.pipe(outgoing);
      });
      upstream.once("error", (error) => {
        if (error.code === "ECONNREFUSED" && index + 1 < ports.length) return forward(index + 1);
        outgoing.writeHead(503, { "Content-Type": "application/json", "Cache-Control": "private, no-store" });
        outgoing.end(JSON.stringify({ detail: "Local upstream unavailable." }));
      });
      upstream.end(Buffer.concat(body));
    }
    forward(0);
  });
}

async function waitFor(url) {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    const response = await fetch(url, { signal: AbortSignal.timeout(1500) }).catch(() => undefined);
    if (response?.ok) return;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(`Readiness timed out at ${url}`);
}

process.once("SIGINT", () => shutdown(0));
process.once("SIGTERM", () => shutdown(0));
if (process.connected) {
  process.on("message", (message) => { if (message === "shutdown") void shutdown(0); });
}

try {
  await Promise.all([publicPort, ...apiPorts, nextPort].map(checkPort));
  await mkdir(working, { recursive: true });
  await Promise.all([database, ...pidFiles].map((file) => rm(file, { force: true })));
  ownsStore = true;
  await run(process.execPath, ["--import", "tsx", "scripts/export-test-seed.ts", seed]);
  await run(python, ["infra/test-api/adapter.py"]);
  apiPorts.forEach((port, index) => launch(python, ["-m", "uvicorn", "adapter:app", "--app-dir", "infra/test-api", "--host", "127.0.0.1", "--port", String(port)], {
    ...shared, CHA_TEST_REPLICA: `replica-${index + 1}`, CHA_TEST_PID_FILE: pidFiles[index],
  }));
  await Promise.all(apiPorts.map((port) => waitFor(`http://127.0.0.1:${port}/readyz`)));
  launch(process.execPath, ["node_modules/next/dist/bin/next", "start", "--hostname", "127.0.0.1", "--port", String(nextPort)], {
    ...shared, INTERNAL_API_ORIGIN: `http://127.0.0.1:${publicPort}/api`, NEXT_TELEMETRY_DISABLED: "1", CHA_ENABLE_TEST_SESSIONS: "1",
  });
  if (process.env.CHA_TEST_HAPROXY) {
    launch(process.env.CHA_TEST_HAPROXY, ["-db", "-f", "infra/haproxy.cfg"]);
  } else {
    gateway = createServer(proxy).listen(publicPort, "127.0.0.1");
    gateway.once("error", (error) => { console.error(error.message); shutdown(1); });
    console.log(`Portable acceptance ingress at http://127.0.0.1:${publicPort}`);
  }
  await waitFor(`http://127.0.0.1:${publicPort}/incidents?mode=fixture`);
  process.send?.("ready");
} catch (error) {
  console.error(error);
  await shutdown(1);
}
