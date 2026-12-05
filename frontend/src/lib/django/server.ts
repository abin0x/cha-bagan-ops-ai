import "server-only";
import { cache } from "react";
import { cookies } from "next/headers";
import { BACKEND_ORIGIN, READ_TIMEOUT_MS } from "@/lib/api/config";
import type { ReadResult } from "@/lib/api/types";
import type { DjangoIncidentDetail, DjangoIncidentList, DjangoKillSwitch, DjangoMerchantDetail, DjangoOperator } from "./types";

/** CHABAGAN_API_MODE=django: the Incidents section runs on the Django session API. Default: the mock. */
export const djangoMode = () => process.env.CHABAGAN_API_MODE === "django";

/** The Django session and CSRF cookies; nothing else is forwarded. */
const DJANGO_COOKIES = ["cb_operator_session", "cb_operator_csrf"] as const;
/** Display name typed at sign-in; only used when no incident detail names the actor. */
export const OPERATOR_NAME_COOKIE = "cb_console_operator";

type Rec = Record<string, unknown>;
const isRec = (x: unknown): x is Rec => typeof x === "object" && x !== null && !Array.isArray(x);

async function readDjango<T>(path: string, valid: (b: unknown) => boolean): Promise<ReadResult<T>> {
  const fetchedAt = new Date().toISOString();
  const jar = await cookies();
  const cookie = DJANGO_COOKIES.map((n) => {
    const c = jar.get(n);
    return c ? `${n}=${c.value}` : null;
  })
    .filter(Boolean)
    .join("; ");
  let res: Response;
  try {
    res = await fetch(`${BACKEND_ORIGIN}${path}`, {
      cache: "no-store",
      headers: { accept: "application/json", ...(cookie ? { cookie } : {}) },
      redirect: "manual",
      signal: AbortSignal.timeout(READ_TIMEOUT_MS),
    });
  } catch (err) {
    const message = err instanceof Error && err.name === "TimeoutError" ? `The backend did not answer within ${READ_TIMEOUT_MS} ms.` : "Backend unreachable.";
    return { ok: false, kind: "unavailable", status: null, message, fetchedAt };
  }
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const b = isRec(body) ? body : null;
    // A 404 without the API's JSON error body: the path itself is not served by this backend.
    if (res.status === 404 && typeof b?.error !== "string") return { ok: false, kind: "not-served", status: 404, message: `The backend does not serve GET ${path.split("?")[0]} yet.`, fetchedAt };
    const message = typeof b?.message === "string" ? b.message : `HTTP ${res.status}`;
    const kind = res.status === 401 || res.status === 403 ? "denied" : res.status === 404 ? "missing" : "unavailable";
    return { ok: false, kind, status: res.status, message: b && typeof b.error === "string" ? `${b.error}: ${message}` : message, fetchedAt };
  }
  if (!valid(body)) return { ok: false, kind: "invalid", status: res.status, message: "The backend returned a shape the console does not recognise.", fetchedAt };
  return { ok: true, data: body as T, fetchedAt };
}

export const listDjangoIncidents = () => readDjango<DjangoIncidentList>("/incidents", (b) => isRec(b) && Array.isArray(b.items));
export const getDjangoIncident = (id: string) =>
  readDjango<DjangoIncidentDetail | DjangoMerchantDetail>(`/incidents/${encodeURIComponent(id)}`, (b) => {
    if (!isRec(b) || typeof b.id !== "string") return false;
    if (b.merchant_readonly === true) {
      return isRec(b.investigation_scope) && typeof b.investigation_scope.merchant === "string" &&
        isRec(b.impact) && Array.isArray(b.merchant_impact) && Array.isArray(b.evidence);
    }
    return isRec(b.operator) && Array.isArray(b.history);
  });
export const getDjangoKillSwitch = () => readDjango<DjangoKillSwitch>("/control/kill-switch", (b) => isRec(b) && typeof b.active === "boolean" && typeof b.version === "number");

/**
 * The signed-in operator. Django has no who-am-I endpoint, so the console reads what the backend
 * already states: the kill-switch control answers only an SRE, and every incident detail carries
 * `operator` (actor, roles, capabilities). Without a visible incident a non-SRE role stays unknown.
 */
export const getDjangoOperator = cache(async (): Promise<DjangoOperator> => {
  const jar = await cookies();
  if (!jar.get("cb_operator_session")) return { signedIn: false };
  const typed = jar.get(OPERATOR_NAME_COOKIE)?.value ?? null;
  const name = typed ? decodeURIComponent(typed) : null;
  const list = await listDjangoIncidents();
  if (!list.ok && list.status === 401) return { signedIn: false };
  if (!list.ok && list.status === 403) return { signedIn: true, actor: name, roles: [], rolesKnown: true, noAccess: true };
  const first = list.ok ? list.data.items[0] : undefined;
  if (first) {
    const detail = await getDjangoIncident(first.id);
    if (detail.ok && !detail.data.merchant_readonly) {
      return { signedIn: true, actor: detail.data.operator.actor, roles: detail.data.operator.roles, rolesKnown: true, noAccess: false };
    }
    if (detail.ok && detail.data.merchant_readonly) {
      const control = await getDjangoKillSwitch();
      if (control.ok) return { signedIn: true, actor: name, roles: ["sre"], rolesKnown: true, noAccess: false };
      return { signedIn: true, actor: name, roles: ["merchant"], rolesKnown: true, noAccess: false };
    }
  }
  const control = await getDjangoKillSwitch();
  if (control.ok) return { signedIn: true, actor: name, roles: ["sre"], rolesKnown: true, noAccess: false };
  return { signedIn: true, actor: name, roles: [], rolesKnown: false, noAccess: false };
});
