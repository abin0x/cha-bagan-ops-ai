// The Django incident contract (backend/entrypoints/api/handoff.py and automation.py), emulated for
// the backend-only mock (DEV_API_BACKEND_ONLY=1) so the console's Django mode can be tested without
// Postgres. Shapes, status codes and error codes follow docs/api.md and the backend views:
//   - form sign-in at /operator/login with CSRF, cookies cb_operator_session and cb_operator_csrf
//   - GET/POST /incidents, GET /incidents/<uuid>, POST attribution | actions | approvals | verification | closure
//   - GET/POST /control/kill-switch
//   - X-CSRFToken on every JSON POST, Idempotency-Key on every incident command
// A timer stands in for the worker: it moves each incident through the same phases the backend does.
// This is test scaffolding: the console never falls back to it when the real backend is configured.

import { createHash, randomBytes, randomUUID } from "node:crypto";
import { contractObservations, contractRevisions, datasets as listDatasets } from "./backend.mjs";

const STEP_MS = Number(process.env.DEV_API_DJANGO_STEP_MS ?? 1500);
const CONTROLLED_DATASET = "corrected/scenario-A";
const HOLD_MINUTES = 5;

/** Demo operators, named as in the README's create_operator examples. */
const USERS = {
  alice: { password: "demo-password", groups: ["sre"] },
  morgan: { password: "demo-password", groups: ["platform"] },
  priya: { password: "demo-password", groups: ["owner:payments-api"] },
  sam: { password: "demo-password", groups: [] },
};

// core/lifecycle/phases.py: running phase → lifecycle status.
const STATUS = {
  INVESTIGATING: "ATTRIBUTING",
  AWAITING_REVIEW: "ATTRIBUTED",
  REVIEWED: "ATTRIBUTED",
  NEEDS_REVIEW: "NEEDS_REVIEW",
  DEGRADED: "NEEDS_REVIEW",
  PLANNING: "PLANNING",
  PROPOSED: "AWAITING_APPROVAL",
  PREPARING_PR: "EXECUTING",
  AWAITING_H2: "AWAITING_APPROVAL",
  AWAITING_CI: "EXECUTING",
  AWAITING_APPLY: "EXECUTING",
  VERIFYING: "VERIFYING",
  AWAITING_H3: "VERIFYING",
  CLOSED: "RESOLVED",
  RECOVERY_HELD: "ESCALATED",
  NO_INCIDENT: null,
};

const sessions = new Map(); // sid → username
const receipts = new Map(); // actor|route|key → { digest, incidentId, seq }
const incidents = new Map(); // uuid → incident
const killSwitch = { active: false, version: 0 };

const deepDigest = (v) => createHash("sha256").update(stable(v)).digest("hex");
function stable(v) {
  if (Array.isArray(v)) return `[${v.map(stable).join(",")}]`;
  if (v && typeof v === "object") return `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${stable(v[k])}`).join(",")}}`;
  return JSON.stringify(v ?? null);
}
const now = () => new Date().toISOString();

function cookies(req) {
  const out = {};
  for (const part of (req.headers.cookie ?? "").split(";")) {
    const i = part.indexOf("=");
    if (i > 0) out[part.slice(0, i).trim()] = decodeURIComponent(part.slice(i + 1).trim());
  }
  return out;
}

function json(res, status, body, headers = {}) {
  res.writeHead(status, { "content-type": "application/json", "cache-control": "no-store", ...headers });
  res.end(JSON.stringify(body));
}
const error = (res, status, code, message, extra = {}) => json(res, status, { error: code, message, ...extra });

async function body(req) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  return Buffer.concat(chunks).toString("utf8");
}

function access(username) {
  const groups = USERS[username]?.groups ?? [];
  const services = groups.filter((g) => g.startsWith("owner:") && g !== "owner:").map((g) => g.slice(6)).sort();
  const roles = new Set(groups.filter((g) => g === "sre" || g === "platform"));
  if (services.length) roles.add("owner");
  return { roles, services };
}

function identify(req, res) {
  const sid = cookies(req).cb_operator_session;
  const username = sid ? sessions.get(sid) : null;
  if (!username) {
    error(res, 401, "authentication-required", "Sign in as a named operator.");
    return null;
  }
  const { roles, services } = access(username);
  if (!roles.size) {
    error(res, 403, "forbidden", "The session has no incident access.");
    return null;
  }
  return { username, roles, services };
}

function csrfOk(req) {
  const c = cookies(req).cb_operator_csrf;
  return Boolean(c) && req.headers["x-csrftoken"] === c;
}

const csrfCookie = (token) => `cb_operator_csrf=${token}; Path=/; SameSite=Lax`;

/* ---------------- evidence ---------------- */

function evidenceFor(datasetId) {
  const p = new URLSearchParams({ dataset: datasetId });
  const o = contractObservations(p);
  const r = contractRevisions(p);
  const impactRow = { id: "EV-IMPACT", kind: "impact", source: "request_observations" };
  return [
    impactRow,
    ...(r.revisions ?? []).map((c) => ({ id: c.id, kind: "change", source: c.source, object: c.object, field: c.field, previous_value: c.previous_value, current_value: c.current_value, commit_sha: c.commit_sha, author: c.author })),
    ...(o.metrics ?? []).map((m) => ({ id: m.id, kind: "metric", name: m.name })),
    ...(o.logs ?? []).map((l) => ({ id: l.id, kind: "log", service: l.service })),
    ...(o.spans ?? []).map((s) => ({ id: s.id, kind: "span", service: s.service })),
  ];
}

function impactFor(datasetId) {
  // Measured from the fixture's request rows, as the backend's impact query does: canary, mesh-rejected
  // and retried attempts are excluded, the rest of the covered window is eligible.
  const o = contractObservations(new URLSearchParams({ dataset: datasetId }));
  let eligible = 0;
  let failed = 0;
  let excluded = 0;
  for (const r of o.requests ?? []) {
    const out = Math.min(r.n, (r.canary ?? 0) + (r.mesh_rejected ?? 0) + (r.retry ?? 0));
    excluded += out;
    eligible += r.n - out;
    if (r.outcome === "error") failed += r.n - out;
  }
  return { failed, eligible, excluded, coverage: 1, window_start: o.window.start, window_end: o.window.end, objective: 0.999 };
}

const priorityOf = (impact) => (impact.coverage >= 1 && impact.eligible >= 100 && impact.failed * 10 >= impact.eligible ? "P1" : "P2");

/* ---------------- incidents ---------------- */

function record(inc, type, actor, payload = {}) {
  const version = inc.history.length + 1;
  inc.history.push({ version, type, actor, occurred_at: now(), payload: { ...payload, lifecycle: { status: STATUS[inc.state] ?? null, phase: inc.state } } });
  return version;
}

function setPhase(inc, phase) {
  inc.state = phase;
}

function summary(inc) {
  return {
    id: inc.id,
    dataset_id: inc.dataset_id,
    scope: inc.scope,
    cutoff: inc.cutoff,
    impact: inc.impact,
    investigation_mode: "hosted",
    state: inc.state,
    status: STATUS[inc.state] ?? null,
    phase: inc.state,
    priority: inc.priority,
    finding_revision: inc.finding_revision,
  };
}

// As safety_gate.current_holds answers for corrected Case A: a recent human change the releasing
// platform engineer must name in acknowledged_holds.
const RELEASE_HOLDS = [
  {
    guard: "human_recency",
    outcome: "hold",
    reason: "a person changed ledger-service 9 minutes before the cutoff; an automated change waits 30 minutes",
    evidence: ["CFG-014"],
    cleared_by: null,
    details: {},
    roles: ["platform"],
  },
];

function releaseSafety(inc) {
  if (inc.state !== "PROPOSED" || inc.dataset_id !== CONTROLLED_DATASET || !inc.proposal || inc.recovery) return undefined;
  return { clearable: RELEASE_HOLDS, deciding_guard: "human_recency", outcome: "hold", status: "held", reason: RELEASE_HOLDS[0].reason, guards: RELEASE_HOLDS, rollback_target: null };
}

function detail(inc) {
  return {
    ...summary(inc),
    evidence_digest: inc.evidence_digest,
    evidence: inc.evidence,
    gaps: [],
    diagnosis: null,
    finding: inc.finding,
    review: inc.review,
    review_advice: null,
    post_incident_review: null,
    proposal: inc.proposal,
    proposal_digest: inc.proposal ? deepDigest(inc.proposal) : null,
    controlled_recovery_enabled: inc.dataset_id === CONTROLLED_DATASET,
    release_safety: releaseSafety(inc),
    recovery: inc.recovery ? { ...inc.recovery.details, status: inc.state, plan_revision: inc.recovery.plan_revision, plan_digest: inc.recovery.plan_digest, effect_id: inc.recovery.effect_id } : null,
    usage: {},
    jobs: inc.jobs,
    history: inc.history,
  };
}

function withOperator(inc, who) {
  const data = detail(inc);
  data.operator = {
    actor: who.username,
    roles: [...who.roles].sort(),
    can_review: (who.roles.has("sre") || who.services.includes(inc.scope)) && ["AWAITING_REVIEW", "NEEDS_REVIEW"].includes(inc.state),
    can_release: who.roles.has("platform"),
    can_approve_merge: who.roles.has("platform"),
    can_close: who.roles.has("sre"),
    can_takeover: who.roles.has("sre"),
  };
  return data;
}

const visible = (who, inc) => who.roles.has("sre") || who.roles.has("platform") || who.services.includes(inc.scope);

function receipt(who, route, key, payloadDigest) {
  const id = `${who.username}|${route}|${key}`;
  const prior = receipts.get(id);
  if (prior && prior.digest !== payloadDigest) return { conflict: true };
  if (prior) return { replay: prior };
  return { id };
}

function result(res, inc, who, rec, replayed) {
  const data = withOperator(inc, who);
  data.receipt = { key: rec.key, event_seq: rec.seq, replayed };
  return json(res, replayed ? 200 : 202, data);
}

/* ---------------- worker ---------------- */

function finding(inc) {
  if (inc.dataset_id !== CONTROLLED_DATASET) {
    return { status: "needs_evidence", summary: "The covered window does not name a supported cause.", owner: "", evidence_ids: ["EV-IMPACT"], change_ids: [], alternative: "", missing_evidence: "Destination-side request counts for the failing window." };
  }
  return {
    status: "finding",
    summary: "maxConnections 200 → 20 and http1MaxPendingRequests 1024 → 10 on DestinationRule/ledger-service make the caller's proxy reject payments with 503 UO while the ledger reports no errors.",
    owner: "TEAM-LEDGER",
    evidence_ids: ["EV-IMPACT", "CFG-014", "LOG-A1", "LOG-A2", "SPN-A3", "MET-A1"],
    change_ids: ["CFG-014"],
    alternative: "CFG-009 raised the same field earlier and was superseded by CFG-014.",
    missing_evidence: "",
    provider: { adapter: "hosted" },
  };
}

function proposal(inc) {
  return {
    status: "proposal",
    action: "propose_revert",
    summary: "Revert the two connection-pool fields on DestinationRule/ledger-service to their values before CFG-014.",
    target: "ledger-service",
    expected_signal: "UO 503 at the caller's proxy returns to zero and the payment error rate falls below 0.1% per minute.",
    verification: "Five consecutive covered healthy minutes on payments-api after the reverted revision is applied.",
    rollback: "Re-apply a41f9c2 through the same Git path.",
    change_ids: ["CFG-014"],
    evidence_ids: ["CFG-014", "LOG-A1", "SPN-A3"],
    finding_revision: inc.finding_revision,
    review: inc.review ? { actor: inc.review.actor, role: inc.review.role } : null,
    patch: [
      { change_id: "CFG-014", target: "ledger-service", field: "trafficPolicy.connectionPool.tcp.maxConnections", from_value: "20", to_value: "200", base_revision: "a41f9c2", repository: "infra/mesh", path: "destinationrules/ledger-service.yaml", object_kind: "DestinationRule" },
      { change_id: "CFG-014", target: "ledger-service", field: "trafficPolicy.connectionPool.http.http1MaxPendingRequests", from_value: "10", to_value: "1024", base_revision: "a41f9c2", repository: "infra/mesh", path: "destinationrules/ledger-service.yaml", object_kind: "DestinationRule" },
    ],
  };
}

const PR_DIFF = `--- a/destinationrules/ledger-service.yaml
+++ b/destinationrules/ledger-service.yaml
@@ -8,9 +8,9 @@ spec:
   trafficPolicy:
     connectionPool:
       tcp:
-        maxConnections: 20
+        maxConnections: 200
       http:
-        http1MaxPendingRequests: 10
+        http1MaxPendingRequests: 1024`;

function step(inc) {
  const r = inc.recovery;
  const held = killSwitch.active && ["PREPARING_PR", "AWAITING_CI", "AWAITING_APPLY"].includes(inc.state);
  if (held) {
    if (r && r.details.hold_reason !== "automation-paused") {
      r.details.hold_reason = "automation-paused";
      record(inc, "controlled_recovery_held", "recovery-worker", { hold_reason: "automation-paused" });
    }
    return;
  }
  switch (inc.state) {
    case "INVESTIGATING": {
      inc.finding = finding(inc);
      inc.finding_revision = 1;
      inc.jobs[0].status = "succeeded";
      setPhase(inc, inc.finding.status === "finding" ? "AWAITING_REVIEW" : "NEEDS_REVIEW");
      record(inc, "reasoning_succeeded", "investigator", { finding_revision: 1, finding: inc.finding });
      break;
    }
    case "PLANNING": {
      inc.proposal = proposal(inc);
      inc.jobs.push({ id: inc.jobs.length + 1, task: "planner", input_revision: inc.finding_revision, priority: inc.priority, status: "succeeded", attempts: 1, error_code: null });
      setPhase(inc, "PROPOSED");
      record(inc, "reasoning_succeeded", "planner", { finding_revision: inc.finding_revision });
      break;
    }
    case "PREPARING_PR": {
      const head = randomBytes(20).toString("hex");
      r.details.pr = { pr_id: `PR-${100 + incidents.size}`, repository: "infra/mesh", target: "DestinationRule/ledger-service", plan_revision: r.plan_revision, base_sha: "a41f9c2e6b0d4f1a9c3e5b7d8f0a2c4e6b8d0f1a", head_sha: head, diff_digest: deepDigest({ head, diff: PR_DIFF }), diff: PR_DIFF, mode: "local-git" };
      r.details.hold_reason = null;
      setPhase(inc, "AWAITING_H2");
      record(inc, "controlled_pr_opened", "recovery-worker", { pr_id: r.details.pr.pr_id, head_sha: head });
      break;
    }
    case "AWAITING_CI": {
      if (!r.details.ci) {
        r.details.ci = { status: "passed", head_sha: r.details.pr.head_sha, checks: { "policy/mesh-limits": true, "lint/yaml": true } };
        record(inc, "controlled_ci_checked", "recovery-worker", r.details.ci);
        break;
      }
      r.details.merge = { revision: randomBytes(20).toString("hex"), merged_at: now() };
      r.details.grant = { ...r.details.grant, status: "consumed" };
      setPhase(inc, "AWAITING_APPLY");
      record(inc, "controlled_pr_merged", "recovery-worker", { revision: r.details.merge.revision });
      break;
    }
    case "AWAITING_APPLY": {
      r.details.applied = { revision: r.details.merge.revision, observed_at: now(), cause_removed: true };
      r.details.verification = { status: "waiting-for-samples", required: HOLD_MINUTES, consecutive_healthy: 0, samples: [], proof: [], budget: null, digest: null };
      setPhase(inc, "VERIFYING");
      record(inc, "controlled_revision_observed", "recovery-worker", r.details.applied);
      break;
    }
    case "VERIFYING": {
      const v = r.details.verification;
      const n = v.samples.length;
      const end = new Date(Date.parse(r.details.applied.observed_at) + (n + 1) * 60000);
      v.samples.push({ window_start: new Date(end.getTime() - 60000).toISOString(), window_end: end.toISOString(), scope: inc.scope, revision: r.details.applied.revision, eligible: 600, failed: 0, overflow: 0 });
      v.consecutive_healthy = v.samples.length;
      v.status = "holding";
      if (v.consecutive_healthy >= HOLD_MINUTES) {
        v.status = "verified";
        v.proof = v.samples.slice(0, HOLD_MINUTES);
        v.budget = { objective: "0.999", original_failed: inc.impact.failed, original_eligible: inc.impact.eligible, post_failed: 0, post_eligible: 3000, post_budget_allowed: "3.000", monthly_budget_status: "unavailable: controlled observations cover only the recorded windows" };
        v.digest = deepDigest({ effect: r.effect_id, applied: r.details.applied, proof: v.proof });
        setPhase(inc, "AWAITING_H3");
      }
      record(inc, "controlled_recovery_measured", "recovery-worker", { effect_id: r.effect_id, verification: { ...v }, hold_reason: null });
      break;
    }
    default:
  }
}

setInterval(() => {
  for (const inc of incidents.values()) step(inc);
}, STEP_MS).unref();

/* ---------------- commands ---------------- */

function start(who, data, key) {
  const datasetId = data.dataset_id;
  if (typeof datasetId !== "string" || !datasetId || datasetId.length > 200) return { status: 422, code: "invalid-field", message: "A valid dataset_id is required." };
  if (!listDatasets().datasets.includes(datasetId)) return { status: 404, code: "unknown-dataset", message: "Unknown fixture dataset." };
  const r = receipt(who, "start", key, deepDigest({ dataset_id: datasetId, cutoff: data.as_of ?? null }));
  if (r.conflict) return { status: 409, code: "idempotency-conflict", message: "This key was used for a different request." };
  if (r.replay) return { replay: r.replay };
  const impact = impactFor(datasetId);
  const inc = {
    id: randomUUID(),
    dataset_id: datasetId,
    scope: "payments-api",
    cutoff: data.as_of ?? "2026-12-03T02:05:00+06:00",
    impact,
    priority: priorityOf(impact),
    state: "INVESTIGATING",
    finding_revision: 0,
    finding: null,
    review: null,
    proposal: null,
    recovery: null,
    evidence: evidenceFor(datasetId),
    jobs: [{ id: 1, task: "investigator", input_revision: 0, priority: priorityOf(impact), status: "queued", attempts: 0, error_code: null }],
    history: [],
  };
  inc.evidence_digest = deepDigest(inc.evidence);
  incidents.set(inc.id, inc);
  const seq = record(inc, "investigation_queued", who.username, { dataset_id: datasetId, cutoff: inc.cutoff, evidence_digest: inc.evidence_digest, priority: inc.priority, impact, mode: "hosted" });
  const rec = { digest: deepDigest({ dataset_id: datasetId, cutoff: data.as_of ?? null }), incidentId: inc.id, seq, key };
  receipts.set(r.id, rec);
  return { inc, rec };
}

function review(inc, who, data, key) {
  const role = who.roles.has("sre") ? "sre" : "owner";
  if (!who.roles.has(role)) return { status: 403, code: "forbidden", message: "Finding review requires an SRE or scoped service owner." };
  if (role === "owner" && !who.services.includes(inc.scope)) return { status: 404, code: "not-found", message: "Unknown incident." };
  if (typeof data.finding_revision !== "number" || data.finding_revision < 1) return { status: 422, code: "invalid-field", message: "A positive finding_revision is required." };
  if (typeof data.evidence_digest !== "string" || !data.evidence_digest) return { status: 422, code: "invalid-field", message: "The displayed evidence_digest is required." };
  if (!["confirm", "correct", "decline"].includes(data.decision)) return { status: 422, code: "invalid-field", message: "Select confirm, correct or decline." };
  const rationale = typeof data.rationale === "string" ? data.rationale : "";
  if (data.decision !== "confirm" && !rationale.trim()) return { status: 422, code: "invalid-field", message: "A correction or decline needs a rationale." };
  if (data.decision === "correct" && (!data.correction || typeof data.correction !== "object")) return { status: 422, code: "invalid-field", message: "A correction requires a complete finding." };
  const r = receipt(who, `review:${inc.id}`, key, deepDigest({ d: data.decision, rev: data.finding_revision, dig: data.evidence_digest, rationale, c: data.correction ?? null }));
  if (r.conflict) return { status: 409, code: "idempotency-conflict", message: "This key was used for a different request." };
  if (r.replay) return { replay: r.replay };
  if (!["AWAITING_REVIEW", "NEEDS_REVIEW"].includes(inc.state)) return { status: 409, code: "invalid-transition", message: `The incident is ${inc.state}; a finding can be reviewed only while awaiting review.` };
  if (data.finding_revision !== inc.finding_revision || data.evidence_digest !== inc.evidence_digest) return { status: 409, code: "stale-revision", message: "The finding or its evidence changed. Reload the incident." };
  if (data.decision === "confirm" && inc.finding?.status !== "finding") return { status: 409, code: "invalid-transition", message: "Only a supported finding can be confirmed." };
  if (data.decision === "correct") {
    inc.finding = { ...data.correction, provider: { adapter: "operator" } };
    inc.finding_revision += 1;
  }
  inc.review = { actor: who.username, role, decision: data.decision, rationale, finding_revision: inc.finding_revision, evidence_digest: inc.evidence_digest, reviewed_at: now() };
  inc.proposal = null;
  setPhase(inc, data.decision === "decline" ? "NEEDS_REVIEW" : inc.finding?.status === "finding" ? "PLANNING" : "REVIEWED");
  const seq = record(inc, "finding_reviewed", who.username, { ...inc.review, finding: inc.finding });
  const rec = { digest: null, incidentId: inc.id, seq, key };
  receipts.set(r.id, { ...rec, digest: deepDigest({ d: data.decision, rev: data.finding_revision, dig: data.evidence_digest, rationale, c: data.correction ?? null }) });
  return { rec };
}

function release(inc, who, data, key) {
  if (!who.roles.has("platform")) return { status: 403, code: "forbidden", message: "This command requires a platform engineer." };
  if (typeof data.plan_revision !== "number" || data.plan_revision < 1) return { status: 422, code: "invalid-field", message: "A positive plan_revision is required." };
  if (typeof data.plan_digest !== "string" || !data.plan_digest) return { status: 422, code: "invalid-field", message: "Supply the displayed plan_digest (at most 200 characters)." };
  const d = deepDigest({ rev: data.plan_revision, dig: data.plan_digest });
  const r = receipt(who, `release:${inc.id}`, key, d);
  if (r.conflict) return { status: 409, code: "idempotency-conflict", message: "This key was used for a different request." };
  if (r.replay) return { replay: r.replay };
  if (killSwitch.active) return { status: 409, code: "automation-paused", message: "Resume automation before releasing a new effect." };
  if (inc.dataset_id !== CONTROLLED_DATASET) return { status: 409, code: "target-out-of-scope", message: "The controlled target is scoped to corrected Case A payments." };
  if (!inc.proposal || data.plan_revision !== inc.finding_revision || data.plan_digest !== deepDigest(inc.proposal)) return { status: 409, code: "stale-revision", message: "The reviewed proposal has changed. Reload the incident." };
  if (inc.state !== "PROPOSED" || inc.recovery) return { status: 409, code: "invalid-transition", message: "This proposal is already released or unavailable." };
  const named = Array.isArray(data.acknowledged_holds) ? data.acknowledged_holds : [];
  if (RELEASE_HOLDS.some((h) => !named.includes(h.guard))) {
    record(inc, "controlled_release_refused", who.username, { role: "platform", error: "recent-human-change", acknowledged_holds: named });
    return { status: 409, code: "recent-human-change", message: "A recent human change holds this action; name the hold to release it." };
  }
  inc.recovery = { effect_id: randomUUID(), plan_revision: data.plan_revision, plan_digest: data.plan_digest, details: { release: { actor: who.username, occurred_at: now() }, hold_reason: null } };
  setPhase(inc, "PREPARING_PR");
  const seq = record(inc, "controlled_pr_requested", who.username, { role: "platform", effect_id: inc.recovery.effect_id, plan_revision: data.plan_revision, plan_digest: data.plan_digest });
  const rec = { digest: d, incidentId: inc.id, seq, key };
  receipts.set(r.id, rec);
  return { rec };
}

const BINDING = ["pr_id", "repository", "target", "plan_revision", "base_sha", "head_sha", "diff_digest"];

function approve(inc, who, data, key) {
  if (!who.roles.has("platform")) return { status: 403, code: "forbidden", message: "This command requires a platform engineer." };
  if (data.decision !== "approve" || data.stage !== "merge") return { status: 422, code: "invalid-field", message: "H2 requires decision=approve and stage=merge." };
  for (const f of BINDING) if (data[f] === undefined || data[f] === "") return { status: 422, code: "invalid-field", message: `Supply the displayed ${f}.` };
  const binding = Object.fromEntries(BINDING.map((f) => [f, data[f]]));
  const d = deepDigest({ binding, rationale: data.rationale ?? "" });
  const r = receipt(who, `h2:${inc.id}`, key, d);
  if (r.conflict) return { status: 409, code: "idempotency-conflict", message: "This key was used for a different request." };
  if (r.replay) return { replay: r.replay };
  if (!inc.recovery) return { status: 409, code: "invalid-transition", message: "Release the reviewed proposal first." };
  if (inc.state !== "AWAITING_H2") return { status: 409, code: "invalid-transition", message: "The pull request is unavailable for H2 review." };
  const pr = inc.recovery.details.pr;
  if (BINDING.some((f) => pr[f] !== binding[f])) return { status: 409, code: "stale-revision", message: "The pull request has changed. Review the current Git diff." };
  const t = Date.now();
  inc.recovery.details.grant = { id: randomUUID(), actor: who.username, purpose: "conditional-merge", status: "active", issued_at: new Date(t).toISOString(), expires_at: new Date(t + 15 * 60000).toISOString(), rationale: data.rationale ?? "", pr: binding };
  inc.recovery.details.ci = null;
  setPhase(inc, "AWAITING_CI");
  const seq = record(inc, "h2_merge_approved", who.username, { role: "platform", ...inc.recovery.details.grant });
  const rec = { digest: d, incidentId: inc.id, seq, key };
  receipts.set(r.id, rec);
  return { rec };
}

function resolution(inc, who, data, key, close) {
  if (!who.roles.has("sre")) return { status: 403, code: "forbidden", message: "This command requires an on-call SRE." };
  const vd = data.verification_digest;
  if (typeof vd !== "string" || !/^[0-9a-f]{64}$/.test(vd)) return { status: 422, code: "invalid-field", message: "Submit the digest displayed for this decision." };
  const field = close ? "closure" : "acknowledgment";
  const d = deepDigest([vd, data.rationale ?? ""]);
  const r = receipt(who, `${field}:${inc.id}`, key, d);
  if (r.conflict) return { status: 409, code: "idempotency-conflict", message: "This key was used for a different request." };
  if (r.replay) return { replay: r.replay };
  const v = inc.recovery?.details.verification;
  if (inc.state !== "AWAITING_H3" || !v?.digest) return { status: 409, code: "verification-missing", message: "Customer recovery needs a complete, healthy hold." };
  if (v.digest !== vd) return { status: 409, code: "stale-revision", message: "The measured verification has changed. Reload for review." };
  const prior = inc.recovery.details.acknowledgment;
  if (close && (!prior || prior.verification_digest !== vd)) return { status: 409, code: "verification-missing", message: "A named SRE must acknowledge this measured verdict first." };
  if (!close && prior && prior.verification_digest === vd) return { status: 409, code: "invalid-transition", message: "This verdict has already been acknowledged." };
  const decision = { actor: who.username, occurred_at: now(), rationale: data.rationale ?? "", verification_digest: vd };
  inc.recovery.details[field] = decision;
  if (close) setPhase(inc, "CLOSED");
  const seq = record(inc, close ? "incident_closed" : "verification_acknowledged", who.username, { role: "sre", ...decision });
  const rec = { digest: d, incidentId: inc.id, seq, key };
  receipts.set(r.id, rec);
  return { rec };
}

/* ---------------- login ---------------- */

function loginPage(res, token, errorText = "") {
  res.writeHead(200, { "content-type": "text/html; charset=utf-8", "set-cookie": csrfCookie(token) });
  res.end(`<!doctype html><title>Operator sign in</title><h1>Operator sign in</h1>${errorText ? `<ul class="errorlist"><li>${errorText}</li></ul>` : ""}
<form method="post" action="/operator/login"><input type="hidden" name="csrfmiddlewaretoken" value="${token}">
<p><label for="id_username">Username:</label><input type="text" name="username" id="id_username"></p>
<p><label for="id_password">Password:</label><input type="password" name="password" id="id_password"></p>
<button type="submit">Sign in</button></form>`);
}

/* ---------------- router ---------------- */

const COMMAND = /^\/incidents\/([0-9a-f-]{36})\/(attribution|actions|approvals|verification|closure)$/;
const DETAIL = /^\/incidents\/([0-9a-f-]{36})$/;

/** Paths of the Django incident contract that this module answers. */
export function isDjangoIncidentPath(path) {
  return path === "/operator/login" || path === "/operator/logout" || path === "/incidents" || path === "/control/kill-switch" || DETAIL.test(path) || COMMAND.test(path);
}

export async function handleDjangoIncidents(req, res, path, method) {
  if (path === "/operator/login") {
    const jar = cookies(req);
    if (method === "GET") return loginPage(res, jar.cb_operator_csrf || randomBytes(16).toString("hex"));
    const form = new URLSearchParams(await body(req));
    if (!jar.cb_operator_csrf || form.get("csrfmiddlewaretoken") !== jar.cb_operator_csrf) {
      res.writeHead(403, { "content-type": "text/html" });
      return res.end("<h1>Forbidden (403)</h1><p>CSRF verification failed. Request aborted.</p>");
    }
    const user = USERS[form.get("username") ?? ""];
    if (!user || user.password !== form.get("password")) return loginPage(res, jar.cb_operator_csrf, "Please enter a correct username and password. Note that both fields may be case-sensitive.");
    const sid = randomBytes(18).toString("hex");
    sessions.set(sid, form.get("username"));
    const rotated = randomBytes(16).toString("hex");
    res.writeHead(302, { location: form.get("next") || "/operator", "set-cookie": [`cb_operator_session=${sid}; Path=/; HttpOnly; SameSite=Lax`, csrfCookie(rotated)] });
    return res.end();
  }
  if (path === "/operator/logout") {
    if (method !== "POST") return error(res, 405, "method-not-allowed", "Use POST.");
    const jar = cookies(req);
    const token = req.headers["x-csrftoken"] ?? new URLSearchParams(await body(req)).get("csrfmiddlewaretoken");
    if (!jar.cb_operator_csrf || token !== jar.cb_operator_csrf) return error(res, 403, "forbidden", "CSRF verification failed.");
    if (jar.cb_operator_session) sessions.delete(jar.cb_operator_session);
    res.writeHead(302, { location: "/operator/login", "set-cookie": "cb_operator_session=; Path=/; Max-Age=0" });
    return res.end();
  }

  const who = identify(req, res);
  if (!who) return;

  if (method === "POST") {
    if (!csrfOk(req)) return error(res, 403, "forbidden", "CSRF verification failed. Send X-CSRFToken from the cb_operator_csrf cookie.");
    if (!(req.headers["content-type"] ?? "").startsWith("application/json")) return error(res, 422, "invalid-field", "Expected an application/json request.");
  }
  let data = {};
  if (method === "POST") {
    try {
      data = JSON.parse((await body(req)) || "{}");
    } catch {
      return error(res, 422, "invalid-field", "Invalid JSON.");
    }
    if (!data || typeof data !== "object" || Array.isArray(data)) return error(res, 422, "invalid-field", "A command must be a JSON object.");
  }

  if (path === "/control/kill-switch") {
    if (!who.roles.has("sre")) return error(res, 403, "forbidden", "Automation controls require a named SRE.");
    if (method === "GET") return json(res, 200, { active: killSwitch.active, version: killSwitch.version });
    if (typeof data.active !== "boolean" || typeof data.version !== "number") return error(res, 422, "invalid-field", "Use a boolean active value and the displayed control version.");
    if (typeof data.rationale !== "string" || !data.rationale.trim()) return error(res, 422, "invalid-field", "Record the reason for stopping or resuming automation.");
    if (data.version !== killSwitch.version) return error(res, 409, "stale-revision", "The control changed. Reload its current version.");
    if (killSwitch.active !== data.active) {
      killSwitch.active = data.active;
      killSwitch.version += 1;
    }
    return json(res, 200, { active: killSwitch.active, version: killSwitch.version });
  }

  const keyOf = () => {
    const k = req.headers["idempotency-key"] ?? data.idempotency_key;
    return typeof k === "string" && k.trim() && k.length <= 128 ? k : null;
  };

  if (path === "/incidents") {
    if (method === "GET") {
      const items = [...incidents.values()].filter((i) => visible(who, i)).reverse().map(summary);
      return json(res, 200, { items, total: items.length });
    }
    if (!who.roles.has("sre")) return error(res, 403, "forbidden", "Only an on-call SRE can start an investigation.");
    const key = keyOf();
    if (!key) return error(res, 422, "invalid-field", "Supply an idempotency key of up to 128 characters.");
    const out = start(who, data, key);
    if (out.code) return error(res, out.status, out.code, out.message);
    if (out.replay) return result(res, incidents.get(out.replay.incidentId), who, out.replay, true);
    return result(res, out.inc, who, out.rec, false);
  }

  const dm = path.match(DETAIL);
  if (dm) {
    const inc = incidents.get(dm[1]);
    if (!inc || !visible(who, inc)) return error(res, 404, "not-found", "Unknown incident.");
    return json(res, 200, withOperator(inc, who));
  }

  const cm = path.match(COMMAND);
  if (cm) {
    const inc = incidents.get(cm[1]);
    if (!inc || !visible(who, inc)) return error(res, 404, "not-found", "Unknown incident.");
    const key = keyOf();
    if (!key) return error(res, 422, "invalid-field", "Supply an idempotency key of up to 128 characters.");
    const run = { attribution: review, actions: release, approvals: approve, verification: (i, w, d, k) => resolution(i, w, d, k, false), closure: (i, w, d, k) => resolution(i, w, d, k, true) }[cm[2]];
    const out = run(inc, who, data, key);
    if (out.code) return error(res, out.status, out.code, out.message);
    if (out.replay) return result(res, inc, who, out.replay, true);
    return result(res, inc, who, out.rec, false);
  }
  return error(res, 404, "not-found", "Unknown path.");
}

/** Test hook: forget every incident, receipt and session. */
export function resetDjangoIncidents() {
  incidents.clear();
  receipts.clear();
  sessions.clear();
  killSwitch.active = false;
  killSwitch.version = 0;
}
