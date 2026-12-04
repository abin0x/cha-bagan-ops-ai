"use client";

import type { DjangoIncidentDetail, DjangoKillSwitch } from "./types";

/**
 * Browser side of the Django session API. Same-origin only: /operator/* and /api/* are mapped to
 * the backend by the ingress. Every JSON POST carries X-CSRFToken from the cb_operator_csrf cookie,
 * and every incident command an Idempotency-Key that stays the same for retries of one intent.
 */

const API = "/api";
const TIMEOUT_MS = 10000;

function csrf(): string {
  const m = document.cookie.match(/(?:^|;\s*)cb_operator_csrf=([^;]+)/);
  return m?.[1] ? decodeURIComponent(m[1]) : "";
}

export function newKey(): string {
  return crypto.randomUUID();
}

/** Django's form sign-in: fetch the form for its CSRF cookie, then post it. A redirect means success. */
export async function signIn(username: string, password: string): Promise<{ ok: true } | { ok: false; message: string }> {
  try {
    const form = await fetch("/operator/login", { credentials: "same-origin", cache: "no-store" });
    if (!form.ok) return { ok: false, message: `The sign-in page answered HTTP ${form.status}.` };
    const token = csrf();
    if (!token) return { ok: false, message: "The backend did not set its CSRF cookie." };
    const res = await fetch("/operator/login", {
      method: "POST",
      credentials: "same-origin",
      redirect: "manual",
      headers: { "content-type": "application/x-www-form-urlencoded", "x-csrftoken": token },
      body: new URLSearchParams({ csrfmiddlewaretoken: token, username, password, next: "/operator" }),
    });
    // fetch hides a manual redirect as an opaque response; the session cookie is already set.
    if (res.type === "opaqueredirect" || (res.status >= 300 && res.status < 400)) {
      document.cookie = `cb_console_operator=${encodeURIComponent(username)}; Path=/; SameSite=Lax`;
      return { ok: true };
    }
    if (res.status === 403) return { ok: false, message: "CSRF verification failed. Reload the page and try again." };
    return { ok: false, message: "The username or password was not accepted." };
  } catch {
    return { ok: false, message: "The backend could not be reached." };
  }
}

export async function signOut(): Promise<void> {
  const token = csrf();
  await fetch("/operator/logout", {
    method: "POST",
    credentials: "same-origin",
    redirect: "manual",
    headers: { "content-type": "application/x-www-form-urlencoded", "x-csrftoken": token },
    body: new URLSearchParams({ csrfmiddlewaretoken: token }),
  }).catch(() => null);
  document.cookie = "cb_console_operator=; Path=/; Max-Age=0";
}

export type DjangoOutcome =
  | { kind: "accepted"; replayed: boolean; data: DjangoIncidentDetail }
  /** 409: the command was refused; `code` and the reasons come from the backend. */
  | { kind: "refused"; status: number; code: string; message: string; reasons: string[] }
  | { kind: "denied" | "invalid" | "missing" | "unavailable"; status: number | null; code: string; message: string };

/** Any extra reason the backend attaches next to `message` (a list or a text field). */
function reasonsOf(body: Record<string, unknown>): string[] {
  const out: string[] = [];
  for (const k of ["reasons", "detail", "details"]) {
    const v = body[k];
    if (typeof v === "string" && v) out.push(v);
    if (Array.isArray(v)) out.push(...v.map(String));
  }
  return out;
}

async function post(path: string, body: Record<string, unknown>, key?: string): Promise<{ status: number | null; body: Record<string, unknown> | null }> {
  try {
    const res = await fetch(`${API}${path}`, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: { "content-type": "application/json", accept: "application/json", "x-csrftoken": csrf(), ...(key ? { "idempotency-key": key } : {}) },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    const data = (await res.json().catch(() => null)) as Record<string, unknown> | null;
    return { status: res.status, body: data };
  } catch {
    return { status: null, body: null };
  }
}

/** POST an incident command. 202 is a first acceptance, 200 a replay of the same key. */
export async function sendCommand(path: string, body: Record<string, unknown>, key: string): Promise<DjangoOutcome> {
  const { status, body: data } = await post(path, body, key);
  if (status === null) return { kind: "unavailable", status: null, code: "unreachable", message: "No answer from the backend. Retrying sends the same key, so it cannot apply twice." };
  if ((status === 200 || status === 202) && data && typeof data.id === "string") {
    const receipt = data.receipt as { replayed?: boolean } | undefined;
    return { kind: "accepted", replayed: status === 200 || receipt?.replayed === true, data: data as unknown as DjangoIncidentDetail };
  }
  const code = typeof data?.error === "string" ? data.error : `http-${status}`;
  const message = typeof data?.message === "string" ? data.message : `HTTP ${status}`;
  if (status === 409) return { kind: "refused", status, code, message, reasons: data ? reasonsOf(data) : [] };
  const kind = status === 401 || status === 403 ? "denied" : status === 404 ? "missing" : status === 400 || status === 422 ? "invalid" : "unavailable";
  return { kind, status, code, message };
}

export async function setKillSwitch(active: boolean, version: number, rationale: string): Promise<{ ok: true; data: DjangoKillSwitch } | { ok: false; code: string; message: string }> {
  const { status, body } = await post("/control/kill-switch", { active, version, rationale });
  if (status === 200 && body && typeof body.active === "boolean") return { ok: true, data: body as unknown as DjangoKillSwitch };
  return { ok: false, code: typeof body?.error === "string" ? body.error : `http-${status ?? "unreachable"}`, message: typeof body?.message === "string" ? body.message : "The backend could not be reached." };
}
