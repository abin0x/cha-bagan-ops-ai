import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { randomBytes, randomUUID } from "node:crypto";
import { once } from "node:events";
import { closeSync, mkdirSync, mkdtempSync, openSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const [python, postgresBin, haproxy] = process.argv.slice(2);
if (!python || !postgresBin || !haproxy || process.argv.length !== 5) {
  console.error("Usage: node frontend/tools/check-r17-failover.mjs <python> <postgres-bin> <haproxy>");
  process.exit(2);
}

const { chromium } = createRequire(import.meta.url)("playwright");
const root = fileURLToPath(new URL("../../", import.meta.url));
const backend = join(root, "backend");
const logRoot = join(backend, "var");
mkdirSync(logRoot, { recursive: true });
const run = mkdtempSync(join(logRoot, "r17-"));
const pgData = join(run, "postgres");
const executable = (name) => join(resolve(postgresBin), process.platform === "win32" ? `${name}.exe` : name);
const loopback = (port) => `http://127.0.0.1:${port}`;
const instances = ["api1", "api2"];
const processes = new Map();
const actor = "r17-sre";
const password = randomBytes(24).toString("hex");

function runCommand(command, args, options = {}) {
  execFileSync(command, args, { cwd: backend, stdio: "inherit", timeout: 60_000, windowsHide: true, ...options });
}

function start(name, command, args, env = process.env) {
  const log = openSync(join(run, `${name}.log`), "a");
  try {
    const child = spawn(command, args, { cwd: backend, stdio: ["ignore", log, log], env, windowsHide: true });
    child.on("error", (error) => console.error(`${name}: ${error.message}`));
    processes.set(name, child);
  } finally {
    closeSync(log);
  }
}

async function kill(name) {
  const child = processes.get(name);
  if (child?.pid && child.exitCode === null && child.signalCode === null) {
    const exited = once(child, "exit");
    child.kill("SIGKILL");
    await exited;
  }
}

async function reservePorts(count) {
  const servers = Array.from({ length: count }, () => createServer());
  try {
    await Promise.all(servers.map(async (server) => {
      server.listen(0, "127.0.0.1");
      await once(server, "listening");
    }));
    return servers.map((server) => server.address().port);
  } finally {
    await Promise.all(servers.filter((server) => server.listening).map((server) =>
      new Promise((done) => server.close(done)),
    ));
  }
}

async function until(label, check, { timeout = 24_000, retryErrors = true } = {}) {
  const end = performance.now() + timeout;
  let lastError;
  do {
    try {
      const value = await check();
      if (value) return value;
    } catch (error) {
      if (!retryErrors) throw error;
      lastError = error;
    }
    await delay(250);
  } while (performance.now() < end);
  throw new Error(`Timed out waiting for ${label}`, { cause: lastError });
}

function nativeProxyConfig(apiPorts, operatorPort, statsPort) {
  // Retain the repository's retry, health check and balancing policy. Change only Docker addresses.
  return readFileSync(join(root, "deploy", "haproxy.cfg"), "utf8")
    .replace(/\r\n/g, "\n")
    .replace(/^resolvers docker\n(?:[ \t]+[^\n]*\n)+\n/m, "")
    .replace(" resolvers docker init-addr last,libc,none", "")
    .replace("bind *:8080", `bind 127.0.0.1:${operatorPort}`)
    .replace("bind *:8404", `bind 127.0.0.1:${statsPort}`)
    .replace("server api1 api1:8000", `server api1 127.0.0.1:${apiPorts.api1}`)
    .replace("server api2 api2:8000", `server api2 127.0.0.1:${apiPorts.api2}`);
}

async function proxyStatus(context, statsPort) {
  const response = await context.request.get(`${loopback(statsPort)}/;csv`, { timeout: 2500 });
  assert.equal(response.status(), 200);
  const [header, ...rows] = (await response.text()).trim().split(/\r?\n/);
  await response.dispose();
  const fields = header.replace(/^#\s*/, "").split(",");
  const status = fields.indexOf("status");
  assert.ok(status >= 0, "HAProxy stats response must contain a status column");
  return Object.fromEntries(rows.map((row) => row.split(","))
    .filter(([backendName, name]) => backendName === "api" && instances.includes(name))
    .map((row) => [row[1], row[status]]));
}

async function requestJson(context, origin, path, expectedStatus, options = {}) {
  const response = await context.request.fetch(`${origin}${path}`, {
    timeout: 4000, maxRedirects: 0, ...options,
  });
  try {
    const body = await response.text();
    const status = response.status();
    const allowed = Array.isArray(expectedStatus) ? expectedStatus : [expectedStatus];
    assert.ok(allowed.includes(status), `${path} returned ${status}, expected ${allowed.join(" or ")}: ${body.slice(0, 400)}`);
    return { instance: response.headers()["x-instance"], status, body: JSON.parse(body) };
  } finally {
    await response.dispose();
  }
}

let browser;
let dbStarted = false;
console.log(`R17 diagnostics: ${run}`);
try {
  const [dbPort, firstPort, secondPort, operatorPort, statsPort] = await reservePorts(5);
  const apiPorts = { api1: firstPort, api2: secondPort };
  const env = {
    ...process.env,
    PYTHONDONTWRITEBYTECODE: "1",
    DJANGO_SETTINGS_MODULE: "config.settings",
    ENV_FILE: join(run, "unused.env"), DB_HOST: "127.0.0.1", DB_PORT: String(dbPort), DB_NAME: "postgres",
    DB_USER: "r17", DB_PASSWORD: randomBytes(24).toString("hex"), DJANGO_SECRET_KEY: randomBytes(32).toString("hex"),
    PORTS_CONFIG: join(backend, "config", "ports.yaml"), SLO_CONFIG: join(backend, "config", "slo.yaml"),
    MECHANISMS_CONFIG: join(backend, "config", "mechanisms.yaml"),
    OPENAI_API_KEY: "", OPENAI_MODEL: "", OPENAI_SERVICE_TIER: "", CONTROLLED_RECOVERY_ROOT: "",
  };
  const passwordFile = join(run, "postgres-password");
  writeFileSync(passwordFile, `${env.DB_PASSWORD}\n`, { mode: 0o600 });
  try {
    runCommand(executable("initdb"), ["-D", pgData, "-U", env.DB_USER, "-A", "scram-sha-256",
      "--encoding=UTF8", "--pwfile", passwordFile]);
  } finally {
    unlinkSync(passwordFile);
  }
  runCommand(executable("pg_ctl"), ["-D", pgData, "-l", join(run, "postgres.log"), "-o", `-h 127.0.0.1 -p ${dbPort}`, "-w", "start"]);
  dbStarted = true;
  runCommand(python, ["manage.py", "migrate", "--noinput", "--verbosity", "0"], { env });
  runCommand(python, ["manage.py", "shell", "-c", [
    "import os",
    "from django.contrib.auth import get_user_model",
    "from django.contrib.auth.models import Group",
    `user = get_user_model().objects.create_user(${JSON.stringify(actor)}, password=os.environ['R17_OPERATOR_PASSWORD'])`,
    "user.groups.add(Group.objects.get_or_create(name='sre')[0])",
  ].join("; ")], { env: { ...env, R17_OPERATOR_PASSWORD: password } });

  const startApi = (name) => start(name, python, ["manage.py", "runserver", `127.0.0.1:${apiPorts[name]}`, "--noreload"],
    { ...env, INSTANCE_ID: name });
  const startWorker = () => start("worker", python, ["manage.py", "run_worker"], { ...env, INSTANCE_ID: "r17-worker" });
  for (const name of instances) startApi(name);
  startWorker();
  const proxyConfig = join(run, "haproxy.cfg");
  writeFileSync(proxyConfig, nativeProxyConfig(apiPorts, operatorPort, statsPort));
  runCommand(haproxy, ["-c", "-f", proxyConfig]);
  start("haproxy", haproxy, ["-db", "-f", proxyConfig]);

  browser = await chromium.launch({ executablePath: process.env.R17_BROWSER_PATH });
  const context = await browser.newContext();
  const page = await context.newPage();
  const origin = loopback(operatorPort);
  const readiness = (url) => requestJson(context, url, "/readyz", 200);

  for (const name of instances) {
    await until(`${name} and the worker to become ready`, async () => {
      const { body, instance } = await readiness(loopback(apiPorts[name]));
      return instance === name && body.checks.worker?.status === "ok";
    });
  }
  await until("both HAProxy backends UP", async () => {
    const status = await proxyStatus(context, statsPort);
    return instances.every((name) => status[name] === "UP");
  });

  await page.goto(`${origin}/operator/login`);
  await page.locator("input[name=username]").fill(actor);
  await page.locator("input[name=password]").fill(password);
  await page.locator("button[type=submit]").click();
  await page.waitForURL(`${origin}/operator`);
  const operatorCookies = await context.cookies(origin);
  const csrf = operatorCookies.find((cookie) => cookie.name === "cb_operator_csrf");
  const session = operatorCookies.find((cookie) => cookie.name === "cb_operator_session");
  assert.ok(csrf, "expected Django to issue an operator CSRF cookie");
  assert.ok(session, "expected Django to issue an operator session cookie");
  const command = (url, path, status, key, data) => requestJson(context, url, path, status, {
    method: "POST", data, headers: { "X-CSRFToken": csrf.value, "Idempotency-Key": key },
  });

  // Advanced L reaches a real rules-based H1 without hosted credentials or Git side effects.
  const fixture = "advanced/scenario-L";
  const openReview = async () => {
    const { body: opened } = await command(origin, "/incidents", 202, randomUUID(), { dataset_id: fixture });
    const path = `/incidents/${opened.id}`;
    const pending = await until("the Case L finding", async () => {
      const { body } = await requestJson(context, origin, path, 200);
      return body.state === "AWAITING_REVIEW" && body;
    });
    return {
      id: opened.id,
      path,
      reviewKey: randomUUID(),
      args: { decision: "confirm", finding_revision: pending.finding_revision, evidence_digest: pending.evidence_digest },
    };
  };
  const assertSavedReview = (body, receipt) => {
    assert.ok(["PLANNING", "PROPOSED"].includes(body.state), `unexpected state after review: ${body.state}`);
    if (body.state === "PROPOSED") {
      assert.equal(body.proposal?.action, "escalate", "Case L has no applicable configuration revert");
    }
    assert.equal(body.operator.actor, actor);
    const events = body.history.filter((event) => event.type === "finding_reviewed");
    assert.equal(events.length, 1);
    assert.equal(events[0].actor, actor);
    assert.equal(events[0].version, receipt.event_seq);
    assert.equal(events[0].payload.lifecycle?.phase, "PLANNING");
    return events.length;
  };

  const { id: incident, path, reviewKey, args } = await openReview();
  const operatorPath = `/operator/${incident}`;
  const first = await command(origin, `${path}/attribution`, 202, reviewKey, args);
  assert.ok(instances.includes(first.instance), `unexpected receipt server ${first.instance}`);
  assert.equal(first.body.state, "PLANNING");
  assert.equal(first.body.receipt.replayed, false);
  assert.equal((await page.goto(`${origin}${operatorPath}`)).status(), 200);

  const survivor = instances.find((name) => name !== first.instance);
  const failoverStarted = performance.now();
  await kill(first.instance);
  const [survivingPage, failoverMilliseconds] = await Promise.all([
    page.reload(),
    until(`${first.instance} DOWN and ${survivor} UP in HAProxy`, async () => {
      const status = await proxyStatus(context, statsPort);
      return status[first.instance] === "DOWN" && status[survivor] === "UP";
    }, { timeout: 12_000 }).then(() => Math.round(performance.now() - failoverStarted)),
  ]);
  assert.equal(survivingPage.status(), 200);
  assert.equal(await survivingPage.headerValue("x-instance"), survivor);
  assert.equal(page.url(), `${origin}${operatorPath}`, "operator must stay signed in on the survivor");
  assert.match(await page.locator("body").innerText(), /Saved diagnosis/);
  const survivingSession = (await context.cookies(origin)).find((cookie) => cookie.name === session.name);
  assert.ok(survivingSession?.value === session.value, "expected the existing session to survive the outage");

  const retry = await command(origin, `${path}/attribution`, 200, reviewKey, args);
  assert.equal(retry.instance, survivor);
  assert.deepEqual(retry.body.receipt, { ...first.body.receipt, replayed: true });
  const readReviewed = async () => {
    const { body, instance } = await requestJson(context, origin, path, 200);
    assert.equal(body.id, incident);
    assert.deepEqual(body.finding, first.body.finding);
    assertSavedReview(body, first.body.receipt);
    return instance;
  };
  assert.equal(await readReviewed(), survivor);

  await kill("worker");
  let readsDuringWorkerOutage = 0;
  await until("degraded worker with continued authenticated reads", async () => {
    const { body } = await readiness(origin);
    assert.equal(await readReviewed(), survivor);
    readsDuringWorkerOutage++;
    return body.degraded.includes("worker");
  }, { retryErrors: false });
  startWorker();
  await until("worker heartbeat to recover", async () => {
    const { body } = await readiness(origin);
    assert.equal(await readReviewed(), survivor);
    return body.checks.worker?.status === "ok";
  }, { retryErrors: false });

  startApi(first.instance);
  await until(`${first.instance} to rejoin HAProxy`, async () =>
    (await proxyStatus(context, statsPort))[first.instance] === "UP",
  );
  await until("restarted API to reopen the original incident through HAProxy", async () =>
    (await readReviewed()) === first.instance,
  );

  const concurrent = await openReview();
  const reviewPath = `${concurrent.path}/attribution`;
  // Address each replica explicitly so round-robin routing cannot put both requests on one API.
  const duplicates = await Promise.all(instances.map((name) =>
    command(loopback(apiPorts[name]), reviewPath, [200, 202], concurrent.reviewKey, concurrent.args),
  ));
  assert.deepEqual(duplicates.map(({ instance }) => instance), instances);
  assert.deepEqual(duplicates.map(({ status }) => status).sort(), [200, 202]);
  const accepted = duplicates.find(({ status }) => status === 202);
  const replayed = duplicates.find(({ status }) => status === 200);
  assert.equal(accepted.body.state, "PLANNING");
  assert.equal(accepted.body.receipt.replayed, false);
  assert.deepEqual(replayed.body.receipt, { ...accepted.body.receipt, replayed: true });
  const conflict = await command(loopback(apiPorts[replayed.instance]), reviewPath, 409, concurrent.reviewKey, {
    ...concurrent.args, rationale: "Changed arguments with the original review key",
  });
  assert.equal(conflict.body.error, "idempotency-conflict");
  const { body: afterConflict } = await requestJson(context, origin, concurrent.path, 200);
  assert.equal(afterConflict.id, concurrent.id);
  const reviewEvents = assertSavedReview(afterConflict, accepted.body.receipt);
  assert.deepEqual(afterConflict.review, accepted.body.review);

  const result = {
    verdict: "haproxy-failover-check-passed",
    revision: execFileSync("git", ["rev-parse", "HEAD"], { cwd: root, encoding: "utf8" }).trim(),
    fixture, incident, receipt: first.body.receipt,
    first: first.instance, survivor, failoverMilliseconds, reviewEvents: 1,
    operatorSessionSurvived: true, readsDuringWorkerOutage, workerRecovered: true, haproxyRejoined: true,
    r5: {
      verdict: "concurrent-review-and-key-conflict-passed", incident: concurrent.id,
      acceptedBy: accepted.instance, replayedBy: replayed.instance, receipt: accepted.body.receipt,
      acceptedStatus: accepted.status, replayedStatus: replayed.status, conflictStatus: conflict.status, reviewEvents,
    },
  };
  writeFileSync(join(run, "result.json"), `${JSON.stringify(result, null, 2)}\n`);
  console.log(JSON.stringify(result, null, 2));
} finally {
  try {
    await browser?.close();
  } finally {
    try {
      await Promise.all([...processes.keys()].map(kill));
    } finally {
      if (dbStarted) runCommand(executable("pg_ctl"), ["-D", pgData, "-m", "fast", "-w", "stop"]);
    }
  }
}
