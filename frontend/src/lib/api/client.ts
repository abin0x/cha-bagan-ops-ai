"use client";

import type { CommandName, CommandResult, ReadResult } from "./types";

/**
 * Browser-side API client for the suggested API in pset_final/docs/API.md.
 * Relative same-origin /api/… URLs only; the ingress maps the prefix to the
 * platform API pool. Every write carries a stable idempotency key (header and
 * body) and the CSRF token. Error bodies are { error, message, detail }.
 */

export const API_BASE = "/api";
const COMMAND_TIMEOUT_MS = 8000;

function csrfToken(): string {
  const m = document.cookie.match(/(?:^|;\s*)cb_csrf=([^;]+)/);
  return m?.[1] ? decodeURIComponent(m[1]) : "";
}

export function newIntentKey(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

export async function readJson<T>(path: string, signal?: AbortSignal): Promise<ReadResult<T>> {
  const fetchedAt = new Date().toISOString();
  try {
    const res = await fetch(`${API_BASE}${path}`, { cache: "no-store", credentials: "same-origin", headers: { accept: "application/json" }, signal });
    const body = await res.json().catch(() => null);
    if (!res.ok) {
      const message = errorMessage(body) ?? `HTTP ${res.status}`;
      const kind = res.status === 401 || res.status === 403 ? "denied" : res.status === 404 ? "missing" : "unavailable";
      return { ok: false, kind, status: res.status, message, fetchedAt };
    }
    return { ok: true, data: body as T, fetchedAt };
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    return { ok: false, kind: "unavailable", status: null, message: "API unreachable.", fetchedAt };
  }
}

/** Accepts the repo error body { error: "<CODE>", message, detail } (and the legacy nested form). */
export function errorCode(body: unknown): string {
  const b = body as { error?: unknown } | null;
  if (!b) return "";
  if (typeof b.error === "string") return b.error;
  if (b.error && typeof b.error === "object") return String((b.error as { code?: string }).code ?? "");
  return "";
}
export function errorMessage(body: unknown): string | null {
  const b = body as { message?: string; error?: { message?: string } } | null;
  if (!b) return null;
  return b.message ?? (typeof b.error === "object" ? b.error?.message ?? null : null);
}

export type CommandOutcome =
  | { kind: "accepted"; result: CommandResult }
  | { kind: "pending"; message: string }
  | { kind: "denied"; message: string }
  | { kind: "missing"; message: string }
  | { kind: "stale"; message: string; detail: Record<string, unknown> }
  | { kind: "conflict"; message: string }
  | { kind: "expired"; message: string }
  | { kind: "refused"; message: string; code: string; detail?: string; context: Record<string, unknown> }
  | { kind: "invalid"; message: string }
  | { kind: "outage"; message: string }
  | { kind: "uncertain"; message: string };

type ErrorBody = Record<string, unknown>;

function classify(status: number, body: ErrorBody | null): CommandOutcome {
  const code = errorCode(body);
  const message = errorMessage(body) ?? `HTTP ${status}`;
  const detail = typeof body?.detail === "string" && body.detail ? body.detail : undefined;
  const withDetail = detail ? `${message} ${detail}` : message;
  if (status === 401 || status === 403) return { kind: "denied", message: withDetail };
  if (status === 404) return { kind: "missing", message: withDetail };
  if (status === 409 && (code === "stale-revision" || code === "stale-version")) return { kind: "stale", message, detail: body ?? {} };
  if (status === 409 && code === "idempotency-conflict") return { kind: "conflict", message };
  if (status === 409 && code.includes("expired")) return { kind: "expired", message };
  if (status === 409) return { kind: "refused", message, code, detail, context: body ?? {} };
  if (status === 400 || status === 422) return { kind: "invalid", message: withDetail };
  return { kind: "outage", message };
}

export interface CommandRequest {
  /** Null for global commands (kill switch). */
  incidentId: string | null;
  command: CommandName | "kill-switch";
  body: Record<string, unknown>;
  /** Stable per operator intent; reuse it for every retry of the same intent. */
  key: string;
}

type Route = "attribution" | "patch" | "plans" | "approvals" | "actions" | "verification" | "closure";

/**
 * Operator intent → suggested-API endpoint and body (pset_final/docs/API.md).
 * The UI speaks in intents; this table is the only place that knows routes.
 */
export const COMMAND_ROUTES: Record<CommandName, { route: Route; extra: Record<string, unknown> }> = {
  "confirm-attribution": { route: "attribution", extra: { decision: "confirm" } },
  "correct-attribution": { route: "attribution", extra: { decision: "correct" } },
  "decline-attribution": { route: "attribution", extra: { decision: "decline" } },
  "change-severity": { route: "patch", extra: { op: "severity" } },
  "return-to-review": { route: "patch", extra: { op: "review" } },
  takeover: { route: "patch", extra: { op: "takeover" } },
  "set-autonomy": { route: "patch", extra: { op: "autonomy" } },
  "stop-agent": { route: "patch", extra: { op: "stop-agent" } },
  "resume-planning": { route: "patch", extra: { op: "resume-planning" } },
  reopen: { route: "patch", extra: { op: "reopen" } },
  "edit-plan": { route: "plans", extra: {} },
  "approve-revision": { route: "approvals", extra: { decision: "approve", stage: "plan" } },
  "approve-merge": { route: "approvals", extra: { decision: "approve", stage: "merge" } },
  "reject-plan": { route: "approvals", extra: { decision: "reject" } },
  escalate: { route: "approvals", extra: { decision: "escalate" } },
  execute: { route: "actions", extra: {} },
  "record-verification": { route: "verification", extra: { outcome: "verified" } },
  "return-to-planning": { route: "verification", extra: { outcome: "return-to-planning" } },
  close: { route: "closure", extra: {} },
};

export function endpointOf(command: CommandName): { method: "POST" | "PATCH"; path: string } {
  const r = COMMAND_ROUTES[command].route;
  return r === "patch" ? { method: "PATCH", path: "/incidents/{id}" } : { method: "POST", path: `/incidents/{id}/${r}` };
}

function commandRequest(req: CommandRequest): { url: string; method: string; body: Record<string, unknown> } {
  if (req.command === "kill-switch") return { url: `${API_BASE}/control/kill-switch`, method: "POST", body: req.body };
  const spec = COMMAND_ROUTES[req.command];
  const id = encodeURIComponent(req.incidentId ?? "");
  const body: Record<string, unknown> = { ...spec.extra, ...req.body, idempotency_key: req.key };
  if (req.command === "edit-plan" && body.plan_revision !== undefined) {
    body.base_revision = body.plan_revision;
    delete body.plan_revision;
  }
  return spec.route === "patch"
    ? { url: `${API_BASE}/incidents/${id}`, method: "PATCH", body }
    : { url: `${API_BASE}/incidents/${id}/${spec.route}`, method: "POST", body };
}

/** Ask the API what happened to an earlier submission with this key. */
export async function reconcile(req: CommandRequest): Promise<CommandOutcome> {
  if (req.command === "kill-switch" || !req.incidentId) return { kind: "uncertain", message: "Result unknown; refresh to see the current state." };
  try {
    const res = await fetch(
      `${API_BASE}/commands/${encodeURIComponent(req.key)}?incident=${encodeURIComponent(req.incidentId)}&route=${encodeURIComponent(COMMAND_ROUTES[req.command].route)}`,
      { cache: "no-store", credentials: "same-origin" },
    );
    if (res.status === 404) return { kind: "uncertain", message: "The API has no record of this submission. Retrying with the same key is safe." };
    const body = await res.json();
    if (body.status === "pending") return { kind: "pending", message: "Still processing on the server." };
    if (body.status === "accepted") return { kind: "accepted", result: { ...body, replayed: true } };
    return classify(body.http_status ?? 409, body as ErrorBody);
  } catch {
    return { kind: "uncertain", message: "Could not reach the API to confirm the result." };
  }
}

export async function sendCommand(req: CommandRequest): Promise<CommandOutcome> {
  let res: Response;
  const { url, method, body: payload } = commandRequest(req);
  try {
    res = await fetch(url, {
      method,
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "content-type": "application/json",
        accept: "application/json",
        "idempotency-key": req.key,
        "x-csrf-token": csrfToken(),
      },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(COMMAND_TIMEOUT_MS),
    });
  } catch {
    // Lost response: the command may or may not have been applied. Reconcile.
    return reconcile(req);
  }
  const body = (await res.json().catch(() => null)) as (CommandResult & ErrorBody) | null;
  if (res.status === 202) return { kind: "pending", message: "Accepted for processing; reconciling." };
  if (res.ok && body) return { kind: "accepted", result: body };
  if (res.status >= 502) {
    const r = await reconcile(req);
    return r.kind === "uncertain" ? { kind: "outage", message: "API temporarily unavailable. Your submission key is kept; retry is safe." } : r;
  }
  return classify(res.status, body);
}

export async function startDemoSession(role: string): Promise<boolean> {
  const res = await fetch(`${API_BASE}/session/demo`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ role }),
  }).catch(() => null);
  return !!res?.ok;
}

export async function endSession(): Promise<void> {
  await fetch(`${API_BASE}/session`, { method: "DELETE", credentials: "same-origin", headers: { "x-csrf-token": csrfToken() } }).catch(() => null);
}

/** Configuration writes (PUT /slo, PUT /agent) and the fault replay (POST /agent/fault-replay). */
export async function sendJson<T>(method: "PUT" | "POST", path: string, body: Record<string, unknown>): Promise<{ ok: true; data: T } | { ok: false; status: number | null; code: string; message: string }> {
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method,
      credentials: "same-origin",
      cache: "no-store",
      headers: { "content-type": "application/json", accept: "application/json", "x-csrf-token": csrfToken() },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(COMMAND_TIMEOUT_MS),
    });
    const data = await res.json().catch(() => null);
    if (!res.ok) {
      const detail = typeof data?.detail === "string" && data.detail ? ` ${data.detail}` : "";
      return { ok: false, status: res.status, code: errorCode(data), message: `${errorMessage(data) ?? `HTTP ${res.status}`}${detail}` };
    }
    return { ok: true, data: data as T };
  } catch {
    return { ok: false, status: null, code: "unavailable", message: "API unreachable. Nothing was changed." };
  }
}
