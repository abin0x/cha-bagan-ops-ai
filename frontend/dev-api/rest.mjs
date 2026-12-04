// REST surface of the suggested API (pset_final/docs/API.md, statement Sections 11-12).
//
// Each write route resolves to one internal transition. Validation runs in the
// statement's order: field presence and type → identifier resolution →
// idempotency → authorisation and approval → state preconditions.
// Error body: { error: "<CODE>", message, detail, ...context }.

const need = (b, f, type = "string") => {
  const v = b[f];
  if (type === "string" && (typeof v !== "string" || v.trim() === "")) return `${f} is required (string).`;
  if (type === "number" && typeof v !== "number") return `${f} is required (number).`;
  if (type === "object" && (typeof v !== "object" || v === null)) return `${f} is required (object).`;
  return null;
};

/**
 * route → (body) → { name, fields: [missing-field messages] } | { error }
 * `name` is the internal transition; the client sends the public body.
 */
export const ROUTES = {
  attribution: (b) => {
    const d = b.decision;
    if (d === "confirm") return { name: "confirm-attribution", check: [] };
    if (d === "correct") return { name: "correct-attribution", check: [need(b, "candidate_id")] };
    if (d === "decline") return { name: "decline-attribution", check: [need(b, "missing_evidence")] };
    return { invalid: ["decision", "decision must be confirm, correct or decline."] };
  },
  patch: (b) => {
    const op = b.op;
    const map = {
      severity: ["change-severity", [need(b, "severity")]],
      review: ["return-to-review", []],
      takeover: ["takeover", []],
      autonomy: ["set-autonomy", [need(b, "level")]],
      "stop-agent": ["stop-agent", []],
      "resume-planning": ["resume-planning", []],
      reopen: ["reopen", []],
    };
    if (!map[op]) return { invalid: ["op", `op must be one of ${Object.keys(map).join(", ")}.`] };
    return { name: map[op][0], check: map[op][1] };
  },
  plans: (b) => ({ name: "edit-plan", check: [need(b, "base_revision", "number"), need(b, "arguments", "object")] }),
  approvals: (b) => {
    const d = b.decision;
    if (d === "approve" && (b.stage ?? "plan") === "plan") return { name: "approve-revision", check: [need(b, "plan_revision", "number"), need(b, "digest")] };
    if (d === "approve" && b.stage === "merge") return { name: "approve-merge", check: [need(b, "digest")] };
    if (d === "reject") return { name: "reject-plan", check: [need(b, "plan_revision", "number")] };
    if (d === "escalate") return { name: "escalate", check: [] };
    return { invalid: ["decision", "decision must be approve, reject or escalate (stage plan|merge for approve)."] };
  },
  actions: (b) => ({ name: "execute", check: [need(b, "plan_id"), need(b, "action")] }),
  verification: (b) => {
    if (b.outcome === "verified") return { name: "record-verification", check: [] };
    if (b.outcome === "return-to-planning") return { name: "return-to-planning", check: [] };
    return { invalid: ["outcome", "outcome must be verified or return-to-planning."] };
  },
  closure: () => ({ name: "close", check: [] }),
};

/** Normalises the public body to the internal one (aliases kept for clarity). */
export function internalBody(name, b) {
  const out = { ...b };
  delete out.idempotency_key;
  if (name === "edit-plan") out.plan_revision = b.base_revision;
  return out;
}

export function routeOf(path, method) {
  let m = path.match(/^\/incidents\/([^/]+)\/(attribution|plans|approvals|actions|verification|closure)$/);
  if (m && method === "POST") return { incidentId: m[1], route: m[2] };
  m = path.match(/^\/incidents\/([^/]+)$/);
  if (m && method === "PATCH") return { incidentId: m[1], route: "patch" };
  return null;
}

export const DETAIL = {
  "approval-missing": "Ask the named approver role to approve this exact revision, then execute again with the same idempotency key.",
  "human-change-recent": "A human owns this outcome. Review with them, or wait for the hold to expire; the incident state is unchanged.",
  "invalid-transition": "Refresh: the incident moved on. The prior state is retained.",
  "verification-missing": "Record a verified recovery (POST /incidents/{id}/verification) before closing.",
  "recovery-not-observed": "Wait for the covered recovery hold to complete, or return the incident to planning.",
  "controller-conflict": "Change the source of truth in Git or disable self-heal first; an out-of-band write would be reverted.",
  "kill-switch": "A platform engineer must lift the global stop.",
  "idempotency-conflict": "Use a new idempotency key for different arguments.",
  "stale-revision": "Reload the plan and review the current revision.",
  "stale-version": "Reload the incident and review what changed.",
  forbidden: "Switch to a role that holds this permission.",
  "not-found": "Check the identifier; no substitute is used.",
  "read-only-replay": "Replays are snapshots; act on the live incident instead.",
};
