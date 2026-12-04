// CHA-BAGAN OPS AI — dev API stub (team-generated, NOT the Django backend in ../backend).
//
// Purpose: lets the Next.js console, its browser tests and a laptop demo run
// on a workstation without Python/Docker. It mimics the proposed contract read
// projections and command contract: session cookie + CSRF double-submit,
// server-side role/scope checks, scoped idempotency keys with digest conflict,
// expected-revision checks, approval binding/invalidation, a simulated
// outbox worker that reconciles one external effect, read-only replays.
//
// Every projection it serves is labelled source_profile = "team-generated".
// Replace with the Django pool behind HAProxy for live/official runs.

import http from "node:http";
import { randomBytes, randomUUID } from "node:crypto";
import { buildWorld, ROLES, ACTORS, CASE_INDEX, digestOf, iso, gitSteps } from "./fixtures.mjs";
import { overview } from "./overview.mjs";
import { datasets as backendDatasets, datasetSlo as backendDatasetSlo, datasetServices as backendDatasetServices, BackendError } from "./backend.mjs";
import { ROUTES, DETAIL, internalBody, routeOf } from "./rest.mjs";
import { services, slo, updateSlo, observations, scenarioList, revisions, agentView, updateAgent, faultReplay, resetConfig, config } from "./platform.mjs";

const PORT = Number(process.env.DEV_API_PORT ?? 8000);
const STEP_MS = Number(process.env.DEV_API_STEP_MS ?? 1500);
const COMMAND_DELAY_MS = Number(process.env.DEV_API_COMMAND_DELAY_MS ?? 350);
const FIXTURE_ROOT = process.env.CHABAGAN_FIXTURE_ROOT ?? null;
const STARTED = Date.now();

let world = buildWorld();
const sessions = new Map(); // sid -> { role, csrf }
const commands = new Map(); // scopedKey -> { actorId, digest, result, status }
const killSwitch = { enabled: false, changed_by: null, changed_at: null };
const workerState = { backlog: 0, last_heartbeat_at: iso(Date.now()), jobs: new Map() };
let replays = buildReplays();

/* ---------------- helpers ---------------- */

function send(res, status, body, headers = {}) {
  const payload = body === undefined ? "" : JSON.stringify(body);
  res.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "private, no-store",
    ...headers,
  });
  res.end(payload);
}

function problem(res, status, code, message, extra = {}) {
  const { detail, ...rest } = extra;
  send(res, status, { error: code, message, detail: detail ?? DETAIL[code] ?? "", ...rest });
}

function parseCookies(req) {
  const out = {};
  for (const part of (req.headers.cookie ?? "").split(";")) {
    const i = part.indexOf("=");
    if (i > 0) out[part.slice(0, i).trim()] = decodeURIComponent(part.slice(i + 1).trim());
  }
  return out;
}

async function readBody(req) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  if (!chunks.length) return {};
  try {
    return JSON.parse(Buffer.concat(chunks).toString("utf8"));
  } catch {
    return null;
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const nowIso = () => iso(Date.now());

function sessionOf(req) {
  const sid = parseCookies(req).cb_session;
  if (!sid) return null;
  const s = sessions.get(sid);
  if (!s) return null;
  const role = ROLES[s.role];
  return { sid, role: s.role, csrf: s.csrf, actor: role.actor, scope: role.scope, label: role.label };
}

function inScope(session, incident) {
  return session.scope.includes("*") || session.scope.includes(incident.scope.service);
}

function scenarioNow(inc) {
  return Date.parse(inc.scenario_clock);
}

function advanceClock(inc, minutes = 0) {
  inc.scenario_clock = iso(scenarioNow(inc) + minutes * 60000);
  inc.last_observation_at = inc.scenario_clock;
}

function appendEvent(inc, type, actor, rationale, extra = {}) {
  const seq = (inc.events.at(-1)?.seq ?? 0) + 1;
  const e = { seq, id: `EVT-${inc.id}-${seq}-${randomBytes(3).toString("hex")}`, at: inc.scenario_clock, type, actor, rationale, outcome: "info", ...extra };
  inc.events.push(e);
  inc.version = seq;
  return e;
}

function summaryOf(inc) {
  const { id, version, title, journey, scope, severity, lifecycle, attribution, owner, headline, next_decision, held, last_observation_at, source_profile, case_label } = inc;
  return { id, version, title, journey, scope, severity, lifecycle, attribution, owner, headline, next_decision, held, last_observation_at, source_profile, case_label };
}

/* ---------------- capabilities ---------------- */

function capabilities(inc, s) {
  const cap = (operation, allowed, reason) => ({ operation, allowed, ...(allowed ? {} : { reason }) });
  const ro = inc.read_only;
  if (ro) {
    return ["confirm-attribution", "correct-attribution", "decline-attribution", "change-severity", "return-to-review", "edit-plan", "approve-revision", "approve-merge", "reject-plan", "escalate", "execute", "record-verification", "return-to-planning", "resume-planning", "takeover", "set-autonomy", "stop-agent", "close", "reopen"].map((op) =>
      cap(op, false, "Historical replay is read-only."),
    );
  }
  const r = s.role;
  const scoped = inScope(s, inc);
  const resolved = inc.lifecycle === "RESOLVED";
  const attrDone = inc.attribution === "CONFIRMED" || inc.attribution === "CORRECTED";
  const p = inc.plan;
  const reviewable = (pl) => pl && ["proposed", "awaiting-approval", "held"].includes(pl.status);
  const target = reviewable(p) ? p : reviewable(inc.next_plan) ? inc.next_plan : null;
  const mergePending = p?.git?.steps.find((x) => x.key === "pr-approved")?.state === "pending";
  const roleName = ROLES[r].label;

  const attrAllowed = (r === "sre" || (r === "owner" && scoped)) && !resolved;
  const attrReason = r === "manager" ? "Engineering managers have read-only access." : r === "platform" ? "Attribution is confirmed by the on-call SRE or the owning service owner." : !scoped ? "Outside your service scope." : resolved ? "Incident is resolved." : "";

  const out = [];
  out.push(cap("confirm-attribution", attrAllowed && ["PROPOSED", "NEEDS_REVIEW"].includes(inc.attribution) && inc.findings.proposal.leading_id !== null, attrAllowed ? (inc.findings.proposal.leading_id === null ? "No supported candidate to confirm; answer the review question or correct." : "Attribution already decided.") : attrReason));
  out.push(cap("correct-attribution", attrAllowed && inc.findings.candidates.length > 0, attrAllowed ? "No candidates to choose from." : attrReason));

  const planRole = r === "platform" || r === "sre";
  out.push(cap("edit-plan", planRole && !!target && attrDone && inc.lifecycle !== "ESCALATED", !planRole ? `${roleName} cannot edit plans.` : !target ? "No editable plan." : !attrDone ? "Confirm or correct attribution first." : "Resume planning first."));

  let approveReason = "";
  if (r !== "platform") approveReason = r === "owner" ? "Mesh changes require the platform engineer's approval." : `${roleName} cannot approve changes.`;
  else if (!target) approveReason = "No plan awaiting approval.";
  else if (!attrDone) approveReason = "Confirm or correct attribution before approving.";
  else if (inc.lifecycle === "ESCALATED") approveReason = "Escalated: a named human must resume planning first.";
  else if (killSwitch.enabled) approveReason = "Kill switch active: all agent writes stopped (L0).";
  else if (target.guards.some((g) => g.outcome === "refuse")) approveReason = "A guard refused this action.";
  out.push(cap("approve-revision", approveReason === "", approveReason));

  out.push(cap("approve-merge", r === "platform" && mergePending && !killSwitch.enabled, r !== "platform" ? "Only a platform engineer approves the exact PR diff for merge." : !mergePending ? "No PR awaiting merge approval." : "Kill switch active."));
  out.push(cap("reject-plan", (r === "platform" || (r === "owner" && scoped)) && !!target, r === "manager" || r === "sre" ? `${roleName} cannot reject plans.` : !scoped ? "Outside your service scope." : "No plan to reject."));
  out.push(cap("resume-planning", r === "sre" && inc.lifecycle === "ESCALATED", r !== "sre" ? "Only the on-call SRE resumes planning." : "Incident is not escalated."));
  out.push(cap("takeover", r === "sre" && !resolved && inc.owner?.id !== s.actor.id, r !== "sre" ? "Only the on-call SRE takes over." : resolved ? "Incident is resolved." : "You already own this incident."));
  out.push(cap("set-autonomy", (r === "sre" || r === "platform") && !resolved && !killSwitch.enabled, r === "sre" || r === "platform" ? (killSwitch.enabled ? "Kill switch active." : "Incident is resolved.") : `${roleName} cannot change autonomy.`));
  out.push(cap("stop-agent", (r === "sre" || r === "platform") && !resolved && inc.autonomy !== "L0", r === "sre" || r === "platform" ? "Agent already stopped (L0)." : `${roleName} cannot stop the agent.`));
  out.push(cap("decline-attribution", attrAllowed && !attrDone && inc.attribution !== "NEEDS_REVIEW", attrAllowed ? "Attribution already decided or already in review." : attrReason));
  const sevRole = r === "sre";
  out.push(cap("change-severity", sevRole && !resolved, sevRole ? "Incident is resolved." : "Only the on-call SRE changes severity."));
  out.push(cap("return-to-review", (r === "sre" || (r === "owner" && scoped)) && !resolved && inc.lifecycle !== "NEEDS_REVIEW", r === "manager" || r === "platform" ? `${roleName} cannot move incidents to review.` : resolved ? "Incident is resolved." : "Already in review."));
  out.push(cap("escalate", (r === "platform" || r === "sre") && !resolved && inc.lifecycle !== "ESCALATED", r === "platform" || r === "sre" ? (resolved ? "Incident is resolved." : "Already escalated.") : `${roleName} cannot escalate.`));
  const approvedPlan = inc.plan && inc.plan.status === "approved";
  let execReason = "";
  if (r !== "platform") execReason = "Only a platform engineer releases an approved action to the worker.";
  else if (!approvedPlan) execReason = "No approved plan revision to execute.";
  else if (killSwitch.enabled) execReason = "Kill switch active: all agent writes stopped (L0).";
  else if (inc.autonomy === "L0" || inc.autonomy === "L1") execReason = `Autonomy ${inc.autonomy}: the agent may not execute. Raise to L2 to execute an approved action.`;
  out.push(cap("execute", execReason === "", execReason));
  const v = inc.verification;
  const holdDone = inc.lifecycle === "VERIFYING" && !!v?.closure.eligible;
  const recorded = v?.recorded?.outcome === "verified";
  out.push(cap("record-verification", r === "sre" && holdDone && !recorded, r !== "sre" ? "Only the on-call SRE records verification." : recorded ? "Verification already recorded." : v?.closure.reason ?? "Recovery hold not started."));
  out.push(cap("return-to-planning", r === "sre" && inc.lifecycle === "VERIFYING" && !recorded, r !== "sre" ? "Only the on-call SRE returns an incident to planning." : "Only while verifying, before verification is recorded."));
  const closeOk = r === "sre" && holdDone && recorded;
  out.push(cap("close", !!closeOk, r !== "sre" ? "Only the on-call SRE closes incidents." : !holdDone ? v?.closure.reason ?? "Verification not started." : "Record the verified recovery first."));
  out.push(cap("reopen", r === "sre" && resolved, r !== "sre" ? "Only the on-call SRE reopens incidents." : "Incident is open."));
  return out;
}

function detailFor(inc, s) {
  return { ...inc, kill_switch: killSwitch.enabled, capabilities: capabilities(inc, s) };
}

/* ---------------- plan helpers ---------------- */

function setGuard(pl, name, outcome, reason, unblock_by) {
  pl.guards = pl.guards.map((g) => (g.name === name ? { name, outcome, reason, ...(unblock_by ? { unblock_by } : {}) } : g));
}

function recomputeDigest(pl) {
  pl.digest = digestOf({ action: pl.action, target: pl.target, revision: pl.revision, args: pl.arguments });
}

function activePlan(inc) {
  const ok = (pl) => pl && ["proposed", "awaiting-approval", "held"].includes(pl.status);
  if (ok(inc.plan)) return { pl: inc.plan, slot: "plan" };
  if (ok(inc.next_plan)) return { pl: inc.next_plan, slot: "next_plan" };
  return { pl: null, slot: null };
}

/* ---------------- simulated worker ---------------- */

function setStep(pl, key, state, detail, atIso) {
  pl.git.steps = pl.git.steps.map((st) => (st.key === key ? { ...st, state, detail, at: atIso } : st));
}

function schedule(incId, fn, delay = STEP_MS) {
  workerState.backlog++;
  setTimeout(() => {
    workerState.backlog--;
    workerState.last_heartbeat_at = nowIso();
    const inc = world.incidents.get(incId);
    if (inc) fn(inc);
  }, delay);
}

function dispatch(inc, pl) {
  const effectId = `EFF-${inc.id}-${String(pl.revision).padStart(2, "0")}`;
  pl.effect_id = effectId;
  pl.status = "dispatched";
  inc.lifecycle = "EXECUTING";
  inc.held = false;
  inc.next_decision = "Worker is opening the scoped PR";
  appendEvent(inc, "action.dispatched", ACTORS.worker, `Outbox job claimed for revision ${pl.revision}; external effect ${effectId} reserved.`, { plan_revision: pl.revision, effect_id: effectId, outcome: "accepted" });
  if (!pl.git) return;
  workerState.jobs.set(effectId, { inc: inc.id, state: "pr" });
  schedule(inc.id, (i) => {
    advanceClock(i, 1);
    const prId = `PR #${130 + Number(i.id.slice(-2))}`;
    // Reconcile by stable effect ID: only one PR per effect.
    if (!pl.git.pr) pl.git.pr = { id: prId, url: null, state: "open" };
    setStep(pl, "pr-opened", "done", `${pl.git.pr.id} in ${pl.git.repository} (simulated host), effect ${effectId}`, i.scenario_clock);
    setStep(pl, "ci", "pending", "CI running on PR head", null);
    appendEvent(i, "pr.opened", ACTORS.worker, `${pl.git.pr.id} opened for revision ${pl.revision}.`, { effect_id: effectId, plan_revision: pl.revision });
    schedule(i.id, (j) => {
      advanceClock(j, 2);
      const head = digestOf({ effectId, head: true }).slice(7, 14);
      setStep(pl, "ci", "done", `CI passed on head ${head}`, j.scenario_clock);
      setStep(pl, "pr-approved", "pending", "Exact PR diff awaits a platform engineer's merge approval", null);
      j.next_decision = "Approve the exact PR diff for merge";
      appendEvent(j, "ci.passed", ACTORS.worker, `CI passed on ${head}.`, { effect_id: effectId });
    });
  });
}

function afterMergeApproval(inc, pl, actor) {
  setStep(pl, "pr-approved", "done", `Exact diff approved by ${actor.name} (digest ${pl.digest.slice(7, 15)})`, inc.scenario_clock);
  appendEvent(inc, "merge.approved", actor, `Exact PR diff approved for merge (digest ${pl.digest}).`, { plan_revision: pl.revision, outcome: "accepted" });
  inc.next_decision = "Worker is merging; waiting for controller sync";
  schedule(inc.id, (i) => {
    advanceClock(i, 1);
    const sha = digestOf({ merge: pl.effect_id }).slice(7, 14);
    pl.git.merged_sha = sha;
    pl.git.pr.state = "merged";
    setStep(pl, "merged", "done", `Merged as ${sha}`, i.scenario_clock);
    setStep(pl, "sync-attempted", "pending", "Waiting for the controller's next reconcile (interval ≤ 10 min)", null);
    appendEvent(i, "pr.merged", ACTORS.worker, `Merged as ${sha}.`, { effect_id: pl.effect_id });
    schedule(i.id, (j) => {
      advanceClock(j, 3);
      pl.git.attempted_sha = sha;
      setStep(pl, "sync-attempted", "done", `lastAttemptedRevision = main@${sha}`, j.scenario_clock);
      setStep(pl, "applied", "pending", "Waiting for lastAppliedRevision to match", null);
      appendEvent(j, "revision.attempted", ACTORS.flux, `Controller attempted main@${sha}.`);
      schedule(j.id, (k) => {
        advanceClock(k, 1);
        pl.git.applied_sha = sha;
        setStep(pl, "applied", "done", `lastAppliedRevision = main@${sha} (matches merged SHA)`, k.scenario_clock);
        pl.status = "completed";
        k.lifecycle = "VERIFYING";
        k.next_decision = "Wait for the covered recovery hold";
        k.verification = {
          ...k.verification,
          cause_removed: { state: "yes", detail: "Overflow/failure counter flat at 0 since the revision applied." },
          applied: { state: "yes", detail: `Controller applied main@${sha}, matching the merged SHA.`, revision: sha },
          symptom: { state: "in-progress", target: "error rate < 0.5% per minute", observed: "—", detail: "Hold running." },
          hold: { ...k.verification.hold, samples: [], consecutive_healthy: 0 },
          closure: { eligible: false, reason: "Hold in progress: 0 of 5 healthy covered intervals.", closed_by: null, closed_at: null, budget_record: null },
        };
        k.impact.annotations = [...k.impact.annotations, { t: k.scenario_clock, kind: "sync", label: `applied ${sha}` }];
        appendEvent(k, "revision.applied", ACTORS.flux, `lastAppliedRevision main@${sha} matches merged SHA. Verification hold started.`);
        appendEvent(k, "cause.removed", ACTORS.agent, "Failure counter flat at 0 after the applied revision.");
        workerState.jobs.delete(pl.effect_id);
        sampleHold(k.id, 0);
      });
    });
  });
}

function sampleHold(incId, n) {
  schedule(incId, (inc) => {
    if (inc.lifecycle !== "VERIFYING") return;
    advanceClock(inc, 1);
    const v = inc.verification;
    const sample = { t: inc.scenario_clock, value: 0.0005 + (n % 3) * 0.0001, healthy: true, covered: true, sample_count: 6000 + n * 37 };
    v.hold.samples = [...v.hold.samples, sample];
    v.hold.consecutive_healthy += 1;
    inc.impact.series = [...inc.impact.series.filter((p) => p.t !== sample.t), { t: sample.t, error_rate: sample.value, retry_rate: 0.012, covered: true }];
    v.symptom = { ...v.symptom, observed: `${(sample.value * 100).toFixed(2)}% per minute` };
    if (v.hold.consecutive_healthy >= v.hold.required_intervals) {
      v.symptom.state = "healthy";
      v.symptom.detail = "Five consecutive covered healthy minutes.";
      v.closure = { eligible: true, reason: "Healthy covered hold complete. A named human may close.", closed_by: null, closed_at: null, budget_record: null };
      v.budget_consumed = inc.impact.budget.consumed_this_incident;
      inc.next_decision = "Close verified incident";
      appendEvent(inc, "symptom.hold.passed", ACTORS.detector, "Five consecutive covered healthy minutes.");
    } else {
      v.closure = { ...v.closure, reason: `Hold in progress: ${v.hold.consecutive_healthy} of ${v.hold.required_intervals} healthy covered intervals.` };
      inc.version += 0; // samples are projections; no event per sample
      inc.version = inc.events.at(-1).seq;
      sampleHold(incId, n + 1);
    }
  });
}

/* ---------------- commands ---------------- */

const COMMANDS = {
  "confirm-attribution": (inc, s, b) => {
    const cand = inc.findings.proposal.leading_id;
    inc.findings.operator = { kind: "confirmed", candidate_id: cand, actor: s.actor, at: inc.scenario_clock, rationale: b.rationale };
    inc.attribution = "CONFIRMED";
    const e = appendEvent(inc, "attribution.confirmed", s.actor, b.rationale, { outcome: "accepted" });
    unlockPlan(inc);
    return { message: "Attribution confirmed.", event: e };
  },
  "correct-attribution": (inc, s, b) => {
    const cand = inc.findings.candidates.find((c) => c.id === b.candidate_id);
    if (!cand) return { refuse: [422, "unknown-candidate", "Candidate does not resolve in this incident."] };
    inc.findings.operator = { kind: "corrected", candidate_id: cand.id, actor: s.actor, at: inc.scenario_clock, rationale: b.rationale };
    inc.attribution = "CORRECTED";
    const e = appendEvent(inc, "attribution.corrected", s.actor, `Corrected to ${cand.id}: ${b.rationale}`, { outcome: "accepted" });
    unlockPlan(inc);
    return { message: `Attribution corrected to ${cand.id}.`, event: e };
  },
  "edit-plan": (inc, s, b) => {
    const { pl } = activePlan(inc);
    if (!pl) return { refuse: [409, "no-plan", "No editable plan."] };
    if (b.plan_revision !== pl.revision) return { refuse: [409, "stale-revision", `Plan is at revision ${pl.revision}; you edited revision ${b.plan_revision}.`, { current_revision: pl.revision }] };
    const args = b.arguments ?? {};
    for (const k of Object.keys(args)) if (!(k in pl.arguments)) return { refuse: [422, "unknown-argument", `Argument ${k} is not part of this action.`] };
    const prev = pl.revision;
    pl.arguments = { ...pl.arguments, ...args };
    pl.revision += 1;
    recomputeDigest(pl);
    const hadApproval = pl.approval.state === "granted" || pl.approval.state === "expired";
    pl.approval = { state: hadApproval ? "invalidated" : "none", by: null, at: null, expires_at: null, bound_revision: null, bound_digest: null, note: hadApproval ? `Approval for revision ${prev} invalidated by edit.` : undefined };
    setGuard(pl, "approval", "pending", `No approval for revision ${pl.revision}.`, "Platform engineer approves this exact revision.");
    const e = appendEvent(inc, "plan.edited", s.actor, `Revision ${prev} → ${pl.revision}: ${b.rationale}`, { plan_revision: pl.revision, outcome: "accepted" });
    if (hadApproval) appendEvent(inc, "approval.invalidated", ACTORS.detector, `Approval bound to revision ${prev} no longer applies.`, { plan_revision: pl.revision, outcome: "held" });
    return { message: `Plan revision ${pl.revision} created; approval required.`, event: e };
  },
  "approve-revision": (inc, s, b) => {
    const { pl } = activePlan(inc);
    if (!pl) return { refuse: [409, "no-plan", "No plan awaiting approval."] };
    if (b.plan_revision !== pl.revision || b.digest !== pl.digest) {
      return { refuse: [409, "stale-revision", `Approval must bind the current revision ${pl.revision} (${pl.digest}).`, { current_revision: pl.revision, current_digest: pl.digest }] };
    }
    // Revalidate the guard chain at dispatch time.
    if (killSwitch.enabled) return { refuse: [409, "kill-switch", "Kill switch active; no new writes."] };
    const refused = pl.guards.find((g) => g.outcome === "refuse");
    if (refused) return { refuse: [409, "guard-refused", `Guard ${refused.name} refused: ${refused.reason}`] };
    const exp = iso(scenarioNow(inc) + 15 * 60000);
    pl.approval = { state: "granted", by: s.actor, at: inc.scenario_clock, expires_at: exp, bound_revision: pl.revision, bound_digest: pl.digest };
    for (const g of pl.guards) {
      if (g.outcome === "hold" || g.outcome === "pending") {
        if (g.name === "approval") setGuard(pl, g.name, "pass", `Approved by ${s.actor.name} for revision ${pl.revision}, digest ${pl.digest.slice(7, 15)}; expires ${exp.slice(11, 16)} UTC.`);
        else if (g.name === "autonomy") setGuard(pl, g.name, "pass", `${inc.autonomy} with named approval for these exact arguments.`);
        else setGuard(pl, g.name, "pass", `Reviewed: exact approval by ${s.actor.name}. ${g.reason}`);
      }
    }
    pl.status = "approved";
    pl.held_reason = null;
    if (inc.next_plan === pl) {
      // promote the next plan to the active plan slot; keep the previous one in history
      inc.previous_plan = inc.plan;
      inc.plan = pl;
      inc.next_plan = null;
    }
    inc.next_decision = `Execute approved revision ${pl.revision}`;
    const e = appendEvent(inc, "approval.granted", s.actor, `Approved revision ${pl.revision} (${pl.digest}). ${b.rationale ?? ""}`.trim(), { plan_revision: pl.revision, outcome: "accepted" });
    return { message: `Revision ${pl.revision} approved. Execute it to release it to the worker.`, event: e };
  },
  "approve-merge": (inc, s, b) => {
    const pl = inc.plan;
    const pending = pl?.git?.steps.find((x) => x.key === "pr-approved")?.state === "pending";
    if (!pending) return { refuse: [409, "no-merge-pending", "No PR awaiting merge approval."] };
    if (b.digest !== pl.digest) return { refuse: [409, "stale-revision", "PR diff digest changed; review again.", { current_digest: pl.digest }] };
    afterMergeApproval(inc, pl, s.actor);
    return { message: "Exact diff approved for merge.", event: inc.events.at(-1), effect_id: pl.effect_id };
  },
  "reject-plan": (inc, s, b) => {
    const { pl } = activePlan(inc);
    if (!pl) return { refuse: [409, "no-plan", "No plan to reject."] };
    if (b.plan_revision !== pl.revision) return { refuse: [409, "stale-revision", `Plan is at revision ${pl.revision}.`, { current_revision: pl.revision }] };
    pl.status = "rejected";
    pl.approval = { ...pl.approval, state: "rejected", by: s.actor, at: inc.scenario_clock };
    inc.lifecycle = "PLANNING";
    inc.held = false;
    inc.next_decision = "Agent re-plans after rejection";
    const e = appendEvent(inc, "plan.rejected", s.actor, b.rationale, { plan_revision: pl.revision, outcome: "accepted" });
    return { message: "Plan rejected.", event: e };
  },
  "resume-planning": (inc, s, b) => {
    inc.lifecycle = "AWAITING_APPROVAL";
    if (inc.next_plan) {
      setGuard(inc.next_plan, "autonomy", "pending", `Autonomy ${inc.autonomy}: named approval required.`);
      inc.next_plan.status = "awaiting-approval";
      inc.next_plan.held_reason = null;
    }
    inc.held = false;
    inc.next_decision = "Approve the guarded Git path";
    const e = appendEvent(inc, "incident.resumed", s.actor, b.rationale, { outcome: "accepted" });
    return { message: "Planning resumed by a named human.", event: e };
  },
  takeover: (inc, s, b) => {
    inc.owner = s.actor;
    const prev = inc.autonomy;
    if (inc.autonomy === "L3" || inc.autonomy === "L2") inc.autonomy = "L1";
    const e = appendEvent(inc, "incident.takeover", s.actor, `${b.rationale} (autonomy ${prev} → ${inc.autonomy})`, { outcome: "accepted" });
    return { message: "You now own this incident.", event: e };
  },
  "set-autonomy": (inc, s, b) => {
    const order = ["L0", "L1", "L2", "L3"];
    const to = b.level;
    if (!order.includes(to)) return { refuse: [422, "invalid-level", "Unknown autonomy level."] };
    const raising = order.indexOf(to) > order.indexOf(inc.autonomy);
    if (raising && s.role !== "platform") return { refuse: [403, "forbidden", "Only a platform engineer raises autonomy."] };
    if (order.indexOf(to) > order.indexOf(inc.autonomy_ceiling)) return { refuse: [403, "above-ceiling", `Ceiling is ${inc.autonomy_ceiling}.`] };
    const prev = inc.autonomy;
    inc.autonomy = to;
    const e = appendEvent(inc, "autonomy.changed", s.actor, `${prev} → ${to}: ${b.rationale}`, { outcome: "accepted" });
    return { message: `Autonomy set to ${to}.`, event: e };
  },
  "stop-agent": (inc, s, b) => {
    const prev = inc.autonomy;
    inc.autonomy = "L0";
    const e = appendEvent(inc, "agent.stopped", s.actor, `${prev} → L0: ${b.rationale}`, { outcome: "accepted" });
    return { message: "Agent stopped for this incident (L0).", event: e };
  },
  close: (inc, s, b) => {
    const v = inc.verification;
    if (inc.lifecycle === "RESOLVED") return { refuse: [409, "invalid-transition", "Incident is already resolved.", { current_status: inc.lifecycle }] };
    if (v?.recorded?.outcome !== "verified") {
      appendEvent(inc, "closure.refused", s.actor, `Closure refused: no recorded verification. ${v?.closure.reason ?? "Verification not started."}`, { outcome: "refused" });
      return { refuse: [409, "verification-missing", "A verified recovery must be recorded before closure.", { current_status: inc.lifecycle, hold: v ? `${v.hold.consecutive_healthy} of ${v.hold.required_intervals}` : null }] };
    }
    inc.lifecycle = "RESOLVED";
    v.closure = { ...v.closure, closed_by: s.actor, closed_at: inc.scenario_clock, budget_record: `BR-${inc.id}: ${((v.budget_consumed ?? 0) * 100).toFixed(2)}% of 30-day error budget consumed` };
    inc.next_decision = `None — closed by ${s.actor.name}`;
    const e = appendEvent(inc, "incident.closed", s.actor, b.rationale, { outcome: "accepted" });
    return { message: "Incident closed.", event: e };
  },
  "decline-attribution": (inc, s, b) => {
    if (inc.lifecycle === "RESOLVED") return { refuse: [409, "invalid-transition", "Incident is resolved; reopen it first.", { current_status: inc.lifecycle }] };
    inc.attribution = "NEEDS_REVIEW";
    inc.lifecycle = "NEEDS_REVIEW";
    inc.held = true;
    inc.next_decision = `Review requested: ${b.missing_evidence}`;
    const e = appendEvent(inc, "attribution.declined", s.actor, `Declined; missing evidence: ${b.missing_evidence}. ${b.rationale}`, { outcome: "accepted" });
    return { message: "Attribution declined; incident routed to review.", event: e };
  },
  "change-severity": (inc, s, b) => {
    if (inc.lifecycle === "RESOLVED") return { refuse: [409, "invalid-transition", "Incident is resolved; reopen it first.", { current_status: inc.lifecycle }] };
    if (!["SEV-1", "SEV-2", "SEV-3", "UNATTRIBUTED"].includes(b.severity)) return { refuse: [422, "invalid-severity", "severity must be SEV-1, SEV-2, SEV-3 or UNATTRIBUTED.", { field: "severity" }] };
    if (b.severity === inc.severity) return { refuse: [409, "invalid-transition", `Severity is already ${b.severity}.`, { current_status: inc.severity }] };
    const prev = inc.severity;
    inc.severity = b.severity === "UNATTRIBUTED" ? null : b.severity;
    const e = appendEvent(inc, "severity.changed", s.actor, `${prev ?? "unset"} → ${b.severity}: ${b.rationale}`, { outcome: "accepted" });
    return { message: `Severity set to ${b.severity}.`, event: e };
  },
  "return-to-review": (inc, s, b) => {
    if (inc.lifecycle === "RESOLVED") return { refuse: [409, "invalid-transition", "Incident is resolved; reopen it first.", { current_status: inc.lifecycle }] };
    inc.lifecycle = "NEEDS_REVIEW";
    inc.held = true;
    inc.next_decision = "Human review of the attribution";
    const e = appendEvent(inc, "incident.review", s.actor, b.rationale, { outcome: "accepted" });
    return { message: "Incident moved back to review.", event: e };
  },
  escalate: (inc, s, b) => {
    if (inc.lifecycle === "RESOLVED") return { refuse: [409, "invalid-transition", "Incident is resolved; reopen it first.", { current_status: inc.lifecycle }] };
    if (inc.lifecycle === "ESCALATED") return { refuse: [409, "invalid-transition", "Incident is already escalated.", { current_status: inc.lifecycle }] };
    inc.lifecycle = "ESCALATED";
    inc.held = true;
    inc.next_decision = "Human incident commander owns recovery";
    const e = appendEvent(inc, "incident.escalated", s.actor, `Escalated with evidence bundle. ${b.rationale}`, { outcome: "accepted" });
    return { message: "Escalated to a human incident commander.", event: e };
  },
  execute: (inc, s, b) => {
    const pl = [inc.plan, inc.next_plan].find((x) => x && x.id === b.plan_id);
    if (killSwitch.enabled) return { refuse: [409, "kill-switch", "Kill switch active; no new writes.", { current_status: inc.lifecycle }] };
    if (["dispatched", "completed"].includes(pl.status)) return { refuse: [409, "invalid-transition", `Plan ${pl.id} is already ${pl.status}.`, { current_status: pl.status, lifecycle: inc.lifecycle }] };
    const human = pl.guards.find((g) => g.name === "human-recency" && g.outcome === "hold");
    const selfHeal = pl.guards.find((g) => g.name === "self-heal-ownership" && g.outcome === "refuse");
    const autoOk = inc.autonomy === "L3" && pl.effect.idempotent && pl.effect.reversible;
    const approved = pl.approval.state === "granted" && pl.approval.bound_revision === pl.revision && pl.approval.bound_digest === pl.digest;
    if (!approved && !autoOk) {
      appendEvent(inc, "action.refused", s.actor, `Execute refused: approval not granted for revision ${pl.revision}.${human ? " " + human.reason : ""}`, { outcome: "refused", plan_revision: pl.revision });
      return { refuse: [409, "approval-missing", `Approval is missing for ${pl.id} revision ${pl.revision}.${human ? " The target was also changed by a human recently." : ""}`, { approver_role: "platform", prior_state: inc.lifecycle, ...(human ? { human_change: human.reason } : {}) }] };
    }
    if (human) {
      appendEvent(inc, "action.refused", s.actor, `Execute refused: ${human.reason}`, { outcome: "refused", plan_revision: pl.revision });
      return { refuse: [409, "human-change-recent", human.reason, { prior_state: inc.lifecycle, human_change: human.reason }] };
    }
    if (selfHeal) {
      appendEvent(inc, "action.refused", s.actor, `Execute refused: ${selfHeal.reason}`, { outcome: "refused", plan_revision: pl.revision });
      return { refuse: [409, "controller-conflict", selfHeal.reason, { prior_state: inc.lifecycle }] };
    }
    if (pl.status !== "approved") return { refuse: [409, "invalid-transition", `Plan ${pl.id} is ${pl.status}; only an approved revision executes.`, { current_status: pl.status }] };
    if (inc.autonomy === "L0" || inc.autonomy === "L1") return { refuse: [409, "invalid-transition", `Autonomy ${inc.autonomy}: the agent may not execute.`, { current_status: inc.autonomy }] };
    dispatch(inc, pl);
    return { message: `Revision ${pl.revision} released to the worker as ${pl.effect_id}.`, event: inc.events.at(-1), effect_id: pl.effect_id };
  },
  "record-verification": (inc, s, b) => {
    const v = inc.verification;
    if (!(inc.lifecycle === "VERIFYING" && v?.closure.eligible)) {
      return { refuse: [409, "recovery-not-observed", v?.closure.reason ?? "Recovery hold not started.", { current_status: inc.lifecycle }] };
    }
    v.recorded = { outcome: "verified", by: s.actor, at: inc.scenario_clock, rationale: b.rationale };
    v.closure = { ...v.closure, reason: `Verified by ${s.actor.name}. A named human may close.` };
    inc.next_decision = "Close verified incident";
    const e = appendEvent(inc, "verification.recorded", s.actor, `Recovery verified: cause removed, revision applied, ${v.hold.consecutive_healthy} healthy covered intervals. ${b.rationale}`, { outcome: "accepted" });
    return { message: "Verified recovery recorded.", event: e };
  },
  "return-to-planning": (inc, s, b) => {
    if (inc.lifecycle !== "VERIFYING") return { refuse: [409, "invalid-transition", "Only a verifying incident returns to planning.", { current_status: inc.lifecycle }] };
    inc.lifecycle = "PLANNING";
    inc.next_decision = "Agent re-plans: recovery not verified";
    const e = appendEvent(inc, "verification.failed", s.actor, `Recovery not verified; returned to planning. ${b.rationale}`, { outcome: "accepted" });
    return { message: "Returned to planning.", event: e };
  },
  reopen: (inc, s, b) => {
    inc.lifecycle = "VERIFYING";
    inc.verification.closure = { ...inc.verification.closure, eligible: false, reason: "Reopened: new hold required." };
    inc.verification.recorded = null;
    inc.verification.hold = { ...inc.verification.hold, consecutive_healthy: 0 };
    inc.next_decision = "Investigate reopened incident";
    const e = appendEvent(inc, "incident.reopened", s.actor, b.rationale, { outcome: "accepted" });
    return { message: "Incident reopened; closure history preserved.", event: e };
  },
};

function unlockPlan(inc) {
  const pl = inc.plan;
  if (pl && pl.status === "proposed") {
    pl.status = "awaiting-approval";
    pl.held_reason = null;
    inc.lifecycle = "AWAITING_APPROVAL";
    inc.next_decision = "Approve or reject plan revision " + pl.revision;
    appendEvent(inc, "plan.ready", ACTORS.agent, `Plan revision ${pl.revision} ready for review.`, { plan_revision: pl.revision });
  } else if (inc.lifecycle === "ATTRIBUTED" || inc.lifecycle === "NEEDS_REVIEW") {
    inc.lifecycle = "PLANNING";
    inc.held = false;
    inc.next_decision = "Agent is planning";
  }
}

async function handleRest(req, res, s, incId, route) {
  // 1. field presence and type
  const body = await readBody(req);
  if (body === null || typeof body !== "object") return problem(res, 400, "invalid-json", "Body is not valid JSON.", { detail: "Send a JSON object." });
  const resolved = ROUTES[route](body);
  if (resolved.invalid) return problem(res, 422, "invalid-field", resolved.invalid[1], { field: resolved.invalid[0] });
  const name = resolved.name;
  const fieldErr = [...resolved.check, typeof body.rationale !== "string" || body.rationale.trim().length < 3 ? "rationale is required (at least 3 characters)." : null].filter(Boolean);
  if (fieldErr.length) return problem(res, 422, "invalid-field", fieldErr[0], { field: fieldErr[0].split(" ")[0], fields: fieldErr });
  const key = req.headers["idempotency-key"] ?? body.idempotency_key;
  if (!key || String(key).length < 8) return problem(res, 422, "invalid-field", "idempotency_key is required (8+ characters).", { field: "idempotency_key" });

  // 2. identifier resolution
  const inc = world.incidents.get(incId);
  if (!inc) return problem(res, 404, "not-found", `Incident ${incId} not found.`);
  if (name === "correct-attribution" && !inc.findings.candidates.some((c) => c.id === body.candidate_id)) return problem(res, 404, "not-found", `Candidate ${body.candidate_id} does not resolve in ${incId}.`, { field: "candidate_id" });
  if (name === "execute" && ![inc.plan, inc.next_plan].some((p) => p && p.id === body.plan_id)) return problem(res, 404, "not-found", `Plan ${body.plan_id} does not resolve in ${incId}.`, { field: "plan_id" });

  // 3. idempotency
  const scoped = `${incId}:${route}:${key}`;
  const internal = internalBody(name, body);
  const digest = digestOf({ route, body: internal });
  const prior = commands.get(scoped);
  if (prior) {
    if (prior.actorId !== s.actor.id) return problem(res, 403, "forbidden", "Not authorized for this command key.");
    if (prior.digest !== digest) return problem(res, 409, "idempotency-conflict", "This idempotency key was used with different arguments.");
    if (prior.status === "pending") return send(res, 202, { ...prior.result, status: "pending", replayed: true });
    appendEvent(inc, name === "execute" ? "action.replayed" : "command.replayed", s.actor, `Replay of ${route} (key ${String(key).slice(0, 8)}…): stored result returned; side effect not applied again.`, { outcome: "replayed", effect_id: prior.result.effect_id ?? undefined });
    return send(res, prior.httpStatus, { ...prior.result, replayed: true });
  }

  // 4. authorisation (approval and state checks run inside the transition)
  if (!inScope(s, inc)) return problem(res, 403, "forbidden", "This incident is outside your service scope.", { required: "service scope", holders: "on-call SRE, platform engineer" });
  const cap = capabilities(inc, s).find((c) => c.operation === name);
  const stateGated = ["close", "execute", "record-verification", "return-to-planning", "escalate", "change-severity", "decline-attribution", "return-to-review"];
  const roleDenied = cap && !cap.allowed && (!stateGated.includes(name) || /Only|cannot|read-only|scope/.test(cap.reason ?? ""));
  if (roleDenied) {
    appendEvent(inc, "command.refused", s.actor, `${name} refused: ${cap.reason}`, { outcome: "refused" });
    return problem(res, 403, "forbidden", cap.reason, { required: name });
  }
  if (body.expected_version !== undefined && body.expected_version !== inc.version && !["approve-revision", "approve-merge", "edit-plan", "reject-plan", "execute"].includes(name)) {
    return problem(res, 409, "stale-version", `Incident moved to version ${inc.version}; refresh and review.`, { current_version: inc.version });
  }

  const pendingResult = { key, command: name, route, incident_id: incId, status: "pending", replayed: false, message: "Processing", event_seq: null, effect_id: null, incident_version: null };
  commands.set(scoped, { actorId: s.actor.id, digest, status: "pending", result: pendingResult, httpStatus: 202 });
  await sleep(COMMAND_DELAY_MS);
  // 5. state preconditions
  const out = COMMANDS[name](inc, s, internal);
  if (out.refuse) {
    const [status, code, message, extra] = out.refuse;
    const result = { ...pendingResult, status: "refused", message, incident_version: inc.version };
    commands.set(scoped, { actorId: s.actor.id, digest, status: "refused", result: { ...result, error: code, detail: DETAIL[code] ?? "", ...(extra ?? {}) }, httpStatus: status });
    return problem(res, status, code, message, extra ?? {});
  }
  const result = { ...pendingResult, status: "accepted", message: out.message, event_seq: out.event?.seq ?? null, effect_id: out.effect_id ?? null, incident_version: inc.version };
  commands.set(scoped, { actorId: s.actor.id, digest, status: "accepted", result, httpStatus: 200 });
  send(res, 200, result);
}

/* ---------------- history ---------------- */

function historyFor(entityId) {
  const out = [];
  for (const inc of world.incidents.values()) {
    for (const e of inc.events) {
      const plans = [inc.plan, inc.next_plan, inc.previous_plan].filter(Boolean);
      const planMatch = plans.some((p) => p.id === entityId && (e.plan_revision !== undefined || /plan|approval|merge|pr\.|action|revision/.test(e.type)));
      if (inc.id === entityId || e.effect_id === entityId || planMatch || e.id === entityId) out.push({ ...e, incident_id: inc.id });
    }
  }
  if (entityId === "SLO") for (const h of config.slo_history) out.push({ seq: 0, id: `SLO-${h.at}`, at: h.at, type: "slo.config.changed", actor: h.actor, rationale: `${h.changes.join("; ")}. ${h.rationale}`, outcome: "accepted", incident_id: null });
  if (entityId === "AGENT") for (const h of config.agent_history) out.push({ seq: 0, id: `AGT-${h.at}`, at: h.at, type: "agent.config.changed", actor: h.actor, rationale: `${h.changes.join("; ")}. ${h.rationale}`, outcome: "accepted", incident_id: null });
  return out;
}

function globalHistory(s, { type, actorKind, limit }) {
  let all = [];
  for (const inc of world.incidents.values()) if (inScope(s, inc)) for (const e of inc.events) all.push({ ...e, incident_id: inc.id, incident_title: inc.title });
  for (const h of config.slo_history) all.push({ seq: 0, id: `SLO-${h.at}`, at: h.at, type: "slo.config.changed", actor: h.actor, rationale: h.changes.join("; "), outcome: "accepted", incident_id: null });
  for (const h of config.agent_history) all.push({ seq: 0, id: `AGT-${h.at}`, at: h.at, type: "agent.config.changed", actor: h.actor, rationale: h.changes.join("; "), outcome: "accepted", incident_id: null });
  if (type) all = all.filter((e) => e.type.startsWith(type));
  if (actorKind) all = all.filter((e) => e.actor?.kind === actorKind);
  all.sort((a, b) => Date.parse(b.at) - Date.parse(a.at) || b.seq - a.seq);
  const types = [...new Set(all.map((e) => e.type.split(".")[0]))].sort();
  return { total: all.length, types, items: all.slice(0, limit) };
}

/* ---------------- replays ---------------- */

function buildReplays() {
  const runs = [];
  const snapshots = new Map();
  const fresh = buildWorld();
  const freeze = (inc) => {
    const snap = structuredClone(inc);
    snap.read_only = true;
    return snap;
  };
  for (const [letter, title, incId] of CASE_INDEX) {
    const seed = 1000 + letter.charCodeAt(0);
    const run_id = `team-${letter.toLowerCase()}-s${seed}`;
    const inc = fresh.incidents.get(incId);
    snapshots.set(run_id, { snap: freeze(inc), evidence: fresh.evidence.get(incId) });
    runs.push({
      run_id, case_id: letter, case_title: title, profile: "team-generated", seed, clock: inc.scenario_clock, status: "available", blocker: null, incident_id: incId,
      outcome: `${inc.lifecycle} · ${inc.attribution}`,
      input_identity: { manifest: "fixtures/team-generated/manifest.json", schema: "team-fixture v1", hash: digestOf({ run_id, incId }) },
    });
  }
  const healthy = fresh.incidents.get("INC-2039");
  snapshots.set("team-healthy-s7", { snap: freeze(healthy), evidence: fresh.evidence.get("INC-2039") });
  runs.splice(1, 0, {
    run_id: "team-healthy-s7", case_id: "A+", case_title: "Healthy recovery after field-level revert", profile: "team-generated", seed: 7, clock: healthy.scenario_clock, status: "available", blocker: null, incident_id: "INC-2039",
    outcome: "RESOLVED · CONFIRMED", input_identity: { manifest: "fixtures/team-generated/manifest.json", schema: "team-fixture v1", hash: digestOf({ run: "healthy" }) },
  });
  const blocker = FIXTURE_ROOT
    ? `Official manifest not found under ${FIXTURE_ROOT}.`
    : "Official fixture distribution not supplied (CHABAGAN_FIXTURE_ROOT unset). Official check blocked.";
  for (const [letter, title] of CASE_INDEX) {
    runs.push({ run_id: `official-${letter.toLowerCase()}`, case_id: letter, case_title: title, profile: "official-corrected", seed: null, clock: null, status: "blocked", blocker, incident_id: null, outcome: null, input_identity: { manifest: null, schema: null, hash: null } });
  }
  runs.push({ run_id: "legacy-b", case_id: "B", case_title: "Canary failure (legacy profile, ≈ 6.98× short burn)", profile: "legacy", seed: null, clock: null, status: "blocked", blocker: "Legacy fixture pack not supplied. Kept separate from corrected B.", incident_id: null, outcome: null, input_identity: { manifest: null, schema: null, hash: null } });
  return { runs, snapshots };
}

function compare(leftId, rightId) {
  const L = replays.snapshots.get(leftId);
  const R = replays.snapshots.get(rightId);
  const runOf = (id) => replays.runs.find((r) => r.run_id === id);
  const syncOf = (snap) => snap.plan?.git?.steps.find((st) => st.key === "applied" && st.state === "done")?.at ?? null;
  const ls = L ? syncOf(L.snap) : null;
  const rs = R ? syncOf(R.snap) : null;
  const verdict = (snap) => {
    if (!snap) return null;
    const v = snap.verification;
    return {
      revision_applied: v.applied.state === "yes" ? `Yes · ${v.applied.revision}` : v.applied.state === "pending" ? "Not yet" : "No",
      cause_removed: v.cause_removed.state === "yes" ? "Yes" : v.cause_removed.state === "no" ? "No" : "Pending",
      symptom: `${v.symptom.state} · ${v.symptom.observed}`,
      hold: `${v.hold.consecutive_healthy} of ${v.hold.required_intervals} consecutive healthy covered intervals`,
      closure: v.closure.closed_by ? `Closed by ${v.closure.closed_by.name}` : v.closure.eligible ? "Eligible for human closure" : `Not eligible: ${v.closure.reason}`,
      lifecycle: snap.lifecycle,
      next_action: snap.next_plan ? `${snap.next_plan.action} — ${snap.next_plan.status}` : snap.next_decision,
      evidence_ids: [v.cause_removed.evidence_id].filter(Boolean),
    };
  };
  const base = {
    left: runOf(leftId), right: runOf(rightId),
    left_sync_at: ls, right_sync_at: rs,
    threshold: L?.snap.verification.hold.threshold ?? 0.005, required_intervals: 5,
    left_verdict: verdict(L?.snap), right_verdict: verdict(R?.snap),
  };
  if (!ls || !rs) {
    const which = [!ls ? leftId : null, !rs ? rightId : null].filter(Boolean).join(" and ");
    return { ...base, aligned: false, alignment_note: `No observed applied revision in ${which}; alignment on sync is unavailable.`, rows: [] };
  }
  const rows = [];
  const pick = (snap, syncIso, off) => {
    const t = iso(Date.parse(syncIso) + off * 60000);
    const hs = snap.verification.hold.samples.find((x) => x.t === t);
    const sp = snap.impact.series.find((x) => x.t === t);
    const sample = hs ?? (sp ? { t, value: sp.error_rate, healthy: sp.error_rate === null ? null : sp.error_rate < snap.verification.hold.threshold, covered: sp.covered, sample_count: null } : null);
    return { sample, retry: sp?.retry_rate ?? null };
  };
  for (let off = -5; off <= 8; off++) {
    const l = pick(L.snap, ls, off);
    const r = pick(R.snap, rs, off);
    rows.push({ offset_min: off, left: l.sample, right: r.sample, left_retry: l.retry, right_retry: r.retry });
  }
  return { ...base, aligned: true, alignment_note: "Rows aligned at the minute each run's controller applied the intended revision (offset 0).", rows };
}

/* ---------------- platform health ---------------- */

function platformHealth() {
  const now = nowIso();
  const lastSeq = Math.max(...[...world.incidents.values()].map((i) => i.version));
  const notDeployed = (key, name, kind, detail) => ({ key, name, kind, status: "unknown", detail, last_ok_at: null, checked_at: now, evidence: "Not deployed in the dev-stub profile (no Docker on this workstation). No backend evidence exists." });
  return {
    observed_at: now,
    adapter_mode: "dev API stub · team-generated fixtures (Django backend not running)",
    last_sync_at: now,
    last_event_seq: lastSeq,
    source_profile: "team-generated",
    components: [
      { key: "api-stub", name: "API (dev stub, single process)", kind: "api", status: "ready", detail: `Serving since ${iso(STARTED).slice(11, 19)} UTC; pid ${process.pid}.`, last_ok_at: now, checked_at: now, evidence: `GET /readyz → 200 at ${now}` },
      notDeployed("api-1", "Django API replica 1", "api"),
      notDeployed("api-2", "Django API replica 2", "api"),
      notDeployed("haproxy", "HAProxy load balancer", "balancer"),
      { key: "worker", name: "Worker (simulated in stub)", kind: "worker", status: workerState.backlog > 20 ? "degraded" : "ready", detail: `${workerState.backlog} scheduled job(s); ${workerState.jobs.size} external effect(s) in flight.`, last_ok_at: workerState.last_heartbeat_at, checked_at: now, evidence: `In-process timer queue; last heartbeat ${workerState.last_heartbeat_at}` },
      notDeployed("postgres", "PostgreSQL (shared state)", "database"),
      notDeployed("collector", "OpenTelemetry Collector Contrib", "collector"),
      notDeployed("prometheus", "Prometheus (metrics)", "backend"),
      notDeployed("loki", "Loki (logs)", "backend"),
      notDeployed("tempo", "Tempo (traces)", "backend"),
      notDeployed("llm", "Hosted GPT model (Reasoning port)", "model"),
      { key: "heartbeat", name: "Dead-man heartbeat", kind: "heartbeat", status: "ready", detail: "Stub heartbeat every request.", last_ok_at: now, checked_at: now, evidence: `Heartbeat ${now}` },
    ],
    worker: { state: workerState.jobs.size ? "processing" : "idle", queue_age_s: workerState.backlog ? Math.round(STEP_MS / 1000) : 0, backlog: workerState.backlog, last_heartbeat_at: workerState.last_heartbeat_at },
    alerts: [
      { name: "CommanderBurnRate (paired 1h/5m)", state: "clear", condition: "Commander API error burn ≥ 14.4× on both 1h and 5m", clear_condition: "Either window < 14.4×", transitions: [{ at: "2026-12-04T06:12:00Z", state: "firing", value: "5m 22.0× · 1h 15.1×" }, { at: "2026-12-04T06:31:00Z", state: "clear", value: "5m 0.4× · 1h 9.8×" }], evidence: "Team-generated alert history (fixture); live alert evaluation requires the Collector stack." },
      { name: "WorkerStall / QueueAge", state: workerState.backlog > 20 ? "firing" : "clear", condition: "Oldest outbox job age > 120 s or no worker heartbeat for 60 s", clear_condition: "Queue age < 30 s and heartbeat present", transitions: [{ at: "2026-12-04T06:40:00Z", state: "firing", value: "queue age 184 s" }, { at: "2026-12-04T06:44:00Z", state: "clear", value: "queue age 3 s" }], evidence: "Fixture transitions + live stub queue depth." },
      { name: "ControllerReversion", state: "clear", condition: "Controller reverted an object ≥ 2× in 30 min", clear_condition: "No reversion for 30 min", transitions: [{ at: "2026-12-04T07:20:00Z", state: "firing", value: "3 reversions (DestinationRule payments-api)" }, { at: "2026-12-04T07:55:00Z", state: "clear", value: "0 reversions in 30 min" }], evidence: "Team-generated controlled reversion drill (fixture)." },
    ],
    platform_slo: { objective: 0.995, good: 19874, total: 19902, window: "24h (team-generated)" },
  };
}

/* ---------------- router ---------------- */

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://localhost");
    let path = url.pathname.replace(/\/+$/, "") || "/";
    if (path.startsWith("/api/")) path = path.slice(4); // tolerate direct calls with prefix
    const method = req.method ?? "GET";

    // Health contract of backend/entrypoints/api/health.py, answered by this one stub instance.
    if (path === "/healthz") return send(res, 200, { status: "ok", instance: "dev-api-stub" }, { "x-instance": "dev-api-stub" });

    // Django SLO API contract (backend/entrypoints/api/slo.py). No session, as in the backend.
    if (path === "/datasets" && method === "GET") return send(res, 200, backendDatasets(), { "x-instance": "dev-api-stub" });
    {
      const ds = path.match(/^\/datasets\/([^/]+)\/([^/]+)\/(slo|services)$/);
      if (ds && method === "GET") {
        try {
          const [set, name] = [decodeURIComponent(ds[1]), decodeURIComponent(ds[2])];
          const body = ds[3] === "slo" ? backendDatasetSlo(set, name, url.searchParams) : backendDatasetServices(set, name);
          return send(res, 200, body, { "x-instance": "dev-api-stub" });
        } catch (err) {
          if (err instanceof BackendError) return send(res, err.status, { error: err.code, message: err.message });
          throw err;
        }
      }
    }
    if (path === "/readyz")
      return send(res, 200, { status: "ready", instance: "dev-api-stub", degraded: [], checks: { database: { status: "ok" }, worker: { status: "ok", worker_id: "stub-worker", last_seen_seconds_ago: 1.0 } } }, { "x-instance": "dev-api-stub" });
    if (path === "/status" && method === "GET")
      return send(res, 200, { instance: "dev-api-stub", ports: { clock: "fixture", metrics_query: "fixture", audit_store: "memory" }, platform_time: "2026-12-03T02:05:00+06:00", events_stored: 0, worker: { status: "ok", worker_id: "stub-worker", last_seen_seconds_ago: 1.0 } }, { "x-instance": "dev-api-stub" });

    // Test-only reset (disabled unless DEV_API_ALLOW_RESET=1)
    if (path === "/__reset" && method === "POST" && process.env.DEV_API_ALLOW_RESET === "1") {
      world = buildWorld();
      commands.clear();
      killSwitch.enabled = false;
      killSwitch.changed_by = null;
      killSwitch.changed_at = null;
      replays = buildReplays();
      resetConfig();
      return send(res, 200, { reset: true });
    }

    if (path === "/session/demo" && method === "POST") {
      const body = await readBody(req);
      const role = body?.role;
      if (!ROLES[role]) return problem(res, 422, "unknown-role", "Unknown demo role.");
      const sid = randomUUID();
      const csrf = randomBytes(16).toString("hex");
      sessions.set(sid, { role, csrf });
      return send(res, 200, { role }, {
        "set-cookie": [
          `cb_session=${sid}; Path=/; HttpOnly; SameSite=Lax`,
          `cb_csrf=${csrf}; Path=/; SameSite=Strict`,
        ],
      });
    }

    const s = sessionOf(req);
    if (!s) return problem(res, 401, "unauthenticated", "No operator session. Choose a demo session.");

    // CSRF double-submit for unsafe methods
    if (method !== "GET" && method !== "HEAD") {
      if (req.headers["x-csrf-token"] !== s.csrf) return problem(res, 403, "csrf", "Missing or invalid CSRF token.");
    }

    if (path === "/session" && method === "GET") {
      return send(res, 200, {
        actor: s.actor, role: s.role, role_label: s.label, scope: s.scope, demo: true,
        kill_switch: { enabled: killSwitch.enabled, allowed: s.role === "platform", reason: s.role === "platform" ? undefined : "Only a platform engineer operates the kill switch.", changed_by: killSwitch.changed_by, changed_at: killSwitch.changed_at },
      });
    }
    if (path === "/session" && method === "DELETE") {
      sessions.delete(s.sid);
      return send(res, 200, { ended: true }, { "set-cookie": ["cb_session=; Path=/; Max-Age=0", "cb_csrf=; Path=/; Max-Age=0"] });
    }

    if (path === "/incidents" && method === "GET") {
      const all = [...world.incidents.values()];
      const visible = all.filter((i) => inScope(s, i));
      return send(res, 200, { items: visible.map(summaryOf), observed_at: nowIso(), source_profile: "team-generated", total: all.length });
    }

    let m = path.match(/^\/incidents\/([^/]+)$/);
    if (m && method === "GET") {
      const inc = world.incidents.get(m[1]);
      if (!inc) return problem(res, 404, "not-found", "Incident not found.");
      if (!inScope(s, inc)) return problem(res, 403, "forbidden", "This incident is outside your service scope.");
      return send(res, 200, detailFor(inc, s));
    }

    m = path.match(/^\/incidents\/([^/]+)\/evidence\/([^/]+)$/);
    if (m && method === "GET") {
      const inc = world.incidents.get(m[1]);
      if (!inc) return problem(res, 404, "not-found", "Incident not found.");
      if (!inScope(s, inc)) return problem(res, 403, "forbidden", "Outside your scope.");
      const e = world.evidence.get(m[1])?.get(m[2]);
      if (!e) return problem(res, 404, "not-found", `Evidence ${m[2]} does not resolve in ${m[1]}.`);
      return send(res, 200, e);
    }

    const rest = routeOf(path, method);
    if (rest) return handleRest(req, res, s, rest.incidentId, rest.route);

    m = path.match(/^\/commands\/([^/]+)$/);
    if (m && method === "GET") {
      const inc = url.searchParams.get("incident");
      const name = url.searchParams.get("route") ?? url.searchParams.get("command");
      const rec = commands.get(`${inc}:${name}:${m[1]}`);
      if (!rec || rec.actorId !== s.actor.id) return problem(res, 404, "not-found", "No command with this key for you.");
      return send(res, 200, { ...rec.result, http_status: rec.httpStatus });
    }

    if (path === "/control/kill-switch" && method === "POST") {
      if (s.role !== "platform") return problem(res, 403, "forbidden", "Only a platform engineer operates the kill switch.");
      const body = await readBody(req);
      if (!body || typeof body.enabled !== "boolean" || !body.rationale) return problem(res, 422, "invalid", "enabled and rationale are required.");
      killSwitch.enabled = body.enabled;
      killSwitch.changed_by = s.actor;
      killSwitch.changed_at = nowIso();
      for (const inc of world.incidents.values()) {
        if (inc.lifecycle === "RESOLVED") continue;
        if (body.enabled) {
          const prev = inc.autonomy;
          inc.autonomy = "L0";
          appendEvent(inc, "kill-switch.enabled", s.actor, `Global stop: ${prev} → L0. ${body.rationale}${inc.plan?.status === "dispatched" ? " Already-dispatched effect continues to reconcile; no fresh writes." : ""}`, { outcome: "accepted" });
        } else {
          appendEvent(inc, "kill-switch.disabled", s.actor, `Global stop lifted (autonomy stays L0 until raised). ${body.rationale}`, { outcome: "accepted" });
        }
      }
      return send(res, 200, { enabled: killSwitch.enabled, changed_by: s.actor, changed_at: killSwitch.changed_at });
    }

    if (path === "/replays" && method === "GET") {
      return send(res, 200, {
        runs: replays.runs, fixture_root: FIXTURE_ROOT, official_pack: "missing",
        evaluation: [
          { metric: "Attribution precision", numerator: 9, denominator: 11, coverage: "11 attributable team cases", note: "Team-generated development labels only." },
          { metric: "Correct abstention", numerator: 2, denominator: 3, coverage: "3 designated blind-spot cases", note: "Team-generated development labels only." },
          { metric: "Evidence-path validity", numerator: 41, denominator: 43, coverage: "43 cited evidence IDs", note: "Reopened at original bounds." },
          { metric: "Official precision", numerator: null, denominator: 0, coverage: "0 official cases", note: "Blocked: official labels unavailable (zero denominator)." },
        ],
      });
    }
    if (path === "/replays/compare" && method === "GET") {
      const l = url.searchParams.get("left");
      const r = url.searchParams.get("right");
      if (!replays.runs.find((x) => x.run_id === l) || !replays.runs.find((x) => x.run_id === r)) return problem(res, 404, "not-found", "Unknown run.");
      return send(res, 200, compare(l, r));
    }
    m = path.match(/^\/replays\/([^/]+)$/);
    if (m && method === "GET") {
      const run = replays.runs.find((x) => x.run_id === m[1]);
      if (!run) return problem(res, 404, "not-found", "Unknown run.");
      const snap = replays.snapshots.get(run.run_id)?.snap ?? null;
      return send(res, 200, {
        run,
        snapshot: snap ? { ...snap, capabilities: capabilities(snap, s) } : null,
        positions: snap ? snap.events.map((e) => ({ seq: e.seq, at: e.at, label: e.type })) : [],
      });
    }
    m = path.match(/^\/replays\/([^/]+)\/evidence\/([^/]+)$/);
    if (m && method === "GET") {
      const e = replays.snapshots.get(m[1])?.evidence.get(m[2]);
      if (!e) return problem(res, 404, "not-found", "Evidence not in this run.");
      return send(res, 200, e);
    }
    if (/^\/replays\/[^/]+\/.+/.test(path) && method !== "GET") {
      return problem(res, 409, "read-only-replay", "Historical replay is read-only; no live command was issued.");
    }

    if (path === "/platform-health" && method === "GET") return send(res, 200, platformHealth());

    /* ---- suggested API: directory, SLO, observations, revisions, history, agent ---- */
    if (path === "/services" && method === "GET") return send(res, 200, services());
    if (path === "/scenarios" && method === "GET") return send(res, 200, { scenarios: scenarioList() });
    if (path === "/slo" && method === "GET") {
      const r = slo(url.searchParams.get("scenario") ?? "A", { service: url.searchParams.get("service") ?? "payments-api", declaredHistory: url.searchParams.get("declared_history") === "1" });
      if (!r) return problem(res, 404, "not-found", `Scenario ${url.searchParams.get("scenario")} not found.`, { field: "scenario" });
      return send(res, 200, { ...r, can_edit: s.role === "platform", edit_reason: s.role === "platform" ? null : "Only a platform engineer changes SLO configuration." });
    }
    if (path === "/slo" && method === "PUT") {
      const body = await readBody(req);
      if (!body) return problem(res, 400, "invalid-json", "Body is not valid JSON.");
      if (typeof body.rationale !== "string" || body.rationale.trim().length < 3) return problem(res, 422, "invalid-field", "rationale is required (at least 3 characters).", { field: "rationale" });
      if (s.role !== "platform") return problem(res, 403, "forbidden", "Only a platform engineer changes SLO configuration.", { required: "platform engineer" });
      const r = updateSlo(body, s.actor, nowIso());
      if (r.error) return problem(res, r.error[0], r.error[1], r.error[2], { detail: r.error[3] });
      return send(res, 200, { status: "accepted", change: r.ok });
    }
    if (path === "/observations" && method === "GET") {
      const r = observations(url.searchParams.get("scenario") ?? "A", url.searchParams.get("kind") ?? "all");
      if (!r) return problem(res, 404, "not-found", `Scenario ${url.searchParams.get("scenario")} not found.`, { field: "scenario" });
      return send(res, 200, r);
    }
    if (path === "/revisions" && method === "GET") {
      return send(res, 200, revisions({ repository: url.searchParams.get("repository") ?? "", path: url.searchParams.get("path") ?? "", object: url.searchParams.get("object") ?? "" }));
    }
    if (path === "/history" && method === "GET") {
      return send(res, 200, globalHistory(s, { type: url.searchParams.get("type") ?? "", actorKind: url.searchParams.get("actor") ?? "", limit: Math.min(500, Number(url.searchParams.get("limit") ?? 200)) }));
    }
    m = path.match(/^\/history\/([^/]+)$/);
    if (m && method === "GET") {
      const items = historyFor(decodeURIComponent(m[1]));
      const inc = world.incidents.get(m[1]);
      if (inc && !inScope(s, inc)) return problem(res, 403, "forbidden", "This incident is outside your service scope.");
      if (!items.length && !inc) return problem(res, 404, "not-found", `No history for ${m[1]}.`, { detail: "Use an incident, plan (PLAN-…), effect (EFF-…) or event ID, or SLO / AGENT." });
      items.sort((a, b) => Date.parse(a.at) - Date.parse(b.at) || a.seq - b.seq);
      return send(res, 200, { entity_id: m[1], items });
    }
    if (path === "/agent" && method === "GET") return send(res, 200, { ...agentView(world, killSwitch), can_edit: s.role === "platform", edit_reason: s.role === "platform" ? null : "Only a platform engineer changes agent configuration." });
    if (path === "/agent" && method === "PUT") {
      const body = await readBody(req);
      if (!body) return problem(res, 400, "invalid-json", "Body is not valid JSON.");
      if (typeof body.rationale !== "string" || body.rationale.trim().length < 3) return problem(res, 422, "invalid-field", "rationale is required (at least 3 characters).", { field: "rationale" });
      if (s.role !== "platform") return problem(res, 403, "forbidden", "Only a platform engineer changes agent configuration.", { required: "platform engineer" });
      const r = updateAgent(body, s.actor, nowIso());
      if (r.error) return problem(res, r.error[0], r.error[1], r.error[2], { detail: r.error[3] });
      return send(res, 200, { status: "accepted", change: r.ok });
    }
    if (path === "/agent/fault-replay" && method === "POST") return send(res, 200, faultReplay());

    if (path === "/overview" && method === "GET") {
      const scoped = { incidents: new Map([...world.incidents].filter(([, i]) => inScope(s, i))) };
      const o = overview(scoped, { range: url.searchParams.get("range") ?? "24h", service: url.searchParams.get("service") ?? "" });
      o.kpis.kill_switch = killSwitch.enabled;
      return send(res, 200, o);
    }

    problem(res, 404, "not-found", `No route ${method} ${path}`);
  } catch (err) {
    console.error(err);
    problem(res, 500, "internal", "Stub error.");
  }
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`[dev-api] team-generated stub listening on http://127.0.0.1:${PORT} (step ${STEP_MS} ms)`);
});

// keep gitSteps import referenced for future fixtures
void gitSteps;
