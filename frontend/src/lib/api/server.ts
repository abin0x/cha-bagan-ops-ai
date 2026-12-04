import "server-only";
import { cookies } from "next/headers";
import { API_ORIGIN, BACKEND_ORIGIN, FORWARDED_COOKIES, READ_TIMEOUT_MS } from "./config";
import { adaptOrInvalid, type Validator } from "./adapt";
import type {
  AgentView,
  BackendDatasets,
  BackendSlo,
  EntityHistory,
  HistoryFeed,
  CompareResult,
  EvidenceRecord,
  IncidentDetail,
  IncidentList,
  Overview,
  PlatformHealth,
  ReadResult,
  ReplayDetail,
  ReplayList,
  Session,
} from "./types";
import * as v from "./adapt";

/**
 * Server-only reader. Forwards the operator's allowlisted session cookie to the
 * API pool, never caches (`no-store`), and maps failures to explicit states so
 * a page can show denied / missing / unavailable instead of stale data.
 */
async function read<T>(path: string, validate: Validator<T>, origin: string = API_ORIGIN): Promise<ReadResult<T>> {
  const fetchedAt = new Date().toISOString();
  const jar = await cookies();
  const cookieHeader = FORWARDED_COOKIES.map((name) => {
    const c = jar.get(name);
    return c ? `${name}=${encodeURIComponent(c.value)}` : null;
  })
    .filter(Boolean)
    .join("; ");

  let res: Response;
  try {
    res = await fetch(`${origin}${path}`, {
      cache: "no-store",
      // The session cookie belongs to the console API; it is never sent to the backend.
      headers: { accept: "application/json", ...(cookieHeader && origin === API_ORIGIN ? { cookie: cookieHeader } : {}) },
      signal: AbortSignal.timeout(READ_TIMEOUT_MS),
    });
  } catch (err) {
    const message = err instanceof Error && err.name === "TimeoutError" ? `API did not answer within ${READ_TIMEOUT_MS} ms.` : "API unreachable.";
    return { ok: false, kind: "unavailable", status: null, message, fetchedAt };
  }

  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (!res.ok) {
    const b = body as { message?: string; detail?: string; error?: unknown } | null;
    const nested = b && typeof b.error === "object" ? (b.error as { message?: string }).message : undefined;
    const message = [b?.message ?? nested ?? `HTTP ${res.status}`, b?.detail].filter(Boolean).join(" ");
    // A 404 without the API error body means the path itself is not served (yet): say so, never fall back.
    if (res.status === 404 && !(b && typeof b.error === "string")) {
      return { ok: false, kind: "not-served", status: 404, message: `The backend does not serve GET ${path.split("?")[0]} yet.`, fetchedAt };
    }
    const kind = res.status === 401 || res.status === 403 ? "denied" : res.status === 404 ? "missing" : "unavailable";
    return { ok: false, kind, status: res.status, message, fetchedAt };
  }
  return adaptOrInvalid(body, validate, fetchedAt);
}

export const getSession = () => read<Session>("/session", v.session);
export const listIncidents = () => read<IncidentList>("/incidents", v.incidentList);
export const getIncident = (id: string) => read<IncidentDetail>(`/incidents/${encodeURIComponent(id)}`, v.incidentDetail);
export const getEvidence = (incidentId: string, evidenceId: string) =>
  read<EvidenceRecord>(`/incidents/${encodeURIComponent(incidentId)}/evidence/${encodeURIComponent(evidenceId)}`, v.evidence);
export const getReplayEvidence = (runId: string, evidenceId: string) =>
  read<EvidenceRecord>(`/replays/${encodeURIComponent(runId)}/evidence/${encodeURIComponent(evidenceId)}`, v.evidence);
export const listReplays = () => read<ReplayList>("/replays", v.replayList);
export const getReplay = (runId: string) => read<ReplayDetail>(`/replays/${encodeURIComponent(runId)}`, v.replayDetail);
export const compareRuns = (left: string, right: string) =>
  read<CompareResult>(`/replays/compare?left=${encodeURIComponent(left)}&right=${encodeURIComponent(right)}`, v.compare);
export const getPlatformHealth = () => read<PlatformHealth>("/platform-health", v.platformHealth);
export const getOverview = (range: string, service: string) =>
  read<Overview>(`/overview?range=${encodeURIComponent(range)}&service=${encodeURIComponent(service)}`, v.overview);

const q = (o: Record<string, string | undefined>) => {
  const p = new URLSearchParams();
  for (const [k, val] of Object.entries(o)) if (val) p.set(k, val);
  const str = p.toString();
  return str ? `?${str}` : "";
};
export const getHistory = (f: { type?: string; actor?: string }) => read<HistoryFeed>(`/history${q({ ...f, limit: "300" })}`, v.historyFeed);
export const getEntityHistory = (id: string) => read<EntityHistory>(`/history/${encodeURIComponent(id)}`, v.entityHistory);
/* Django backend (backend/entrypoints/api/slo.py). Paths keep the backend’s own /api prefix. */
export const getBackendDatasets = () => read<BackendDatasets>("/api/datasets", v.backendDatasets, BACKEND_ORIGIN);
export const getBackendSlo = (datasetId: string, f: { objective?: string; asOf?: string }) => {
  const [set, name] = datasetId.split("/");
  return read<BackendSlo>(`/api/datasets/${encodeURIComponent(set ?? "")}/${encodeURIComponent(name ?? "")}/slo${q({ objective: f.objective, as_of: f.asOf })}`, v.backendSlo, BACKEND_ORIGIN);
};
export const getBackendServices = (datasetId: string) => {
  const [set, name] = datasetId.split("/");
  return read<import("./types").BackendServices>(`/api/datasets/${encodeURIComponent(set ?? "")}/${encodeURIComponent(name ?? "")}/services`, v.backendServices, BACKEND_ORIGIN);
};
/* Contract read paths: served by the backend (Django), addressed by dataset id. */
export const getContractServices = (dataset: string) => read<import("./types").ContractServices>(`/services${q({ dataset })}`, v.contractServices, BACKEND_ORIGIN);
export const getContractRevisions = (dataset: string, object?: string) => read<import("./types").ContractRevisions>(`/revisions${q({ dataset, object })}`, v.contractRevisions, BACKEND_ORIGIN);
export const getContractSlo = (dataset?: string, objective?: string) => read<import("./types").ContractSlo>(`/slo${q({ dataset, objective })}`, v.contractSlo, BACKEND_ORIGIN);
export const getContractObservations = (dataset: string) => read<import("./types").ContractObservations>(`/observations${q({ dataset })}`, v.contractObservations, BACKEND_ORIGIN);
export const getBackendDiagnosis = (datasetId: string) => {
  const [set, name] = datasetId.split("/");
  return read<import("./types").BackendDiagnosis>(`/api/datasets/${encodeURIComponent(set ?? "")}/${encodeURIComponent(name ?? "")}/diagnosis`, v.backendDiagnosis, BACKEND_ORIGIN);
};
export const getAgent = () => read<AgentView>("/agent", v.agent);

/**
 * Probes the backend the way HAProxy does: several GET /healthz (round-robin shows
 * each instance through X-Instance), one GET /readyz (503 still carries a body) and
 * one GET /status. Never throws; an unreachable backend is reported as such.
 */
export async function probeBackend(): Promise<import("./types").BackendProbe> {
  const hit = async (path: string) => {
    const t0 = Date.now();
    try {
      const res = await fetch(`${BACKEND_ORIGIN}${path}`, { cache: "no-store", headers: { accept: "application/json" }, signal: AbortSignal.timeout(READ_TIMEOUT_MS) });
      let body: unknown = null;
      try {
        body = await res.json();
      } catch {
        body = null;
      }
      const instance = res.headers.get("x-instance") ?? ((body as { instance?: string } | null)?.instance ?? null);
      return { hit: { path, http: res.status, instance, ms: Date.now() - t0 }, body };
    } catch (err) {
      const error = err instanceof Error && err.name === "TimeoutError" ? `no answer within ${READ_TIMEOUT_MS} ms` : "unreachable";
      return { hit: { path, http: null, instance: null, ms: Date.now() - t0, error }, body: null };
    }
  };
  const health = await Promise.all([hit("/healthz"), hit("/healthz"), hit("/healthz"), hit("/healthz")]);
  const [ready, status] = await Promise.all([hit("/readyz"), hit("/status")]);
  const isReady = (b: unknown): b is import("./types").BackendReady => !!b && typeof b === "object" && "checks" in b && "status" in b;
  const isStatus = (b: unknown): b is import("./types").BackendStatus => !!b && typeof b === "object" && "ports" in b && "worker" in b;
  return {
    origin: BACKEND_ORIGIN,
    checked_at: new Date().toISOString(),
    hits: [...health, ready, status].map((h) => h.hit),
    ready: isReady(ready.body) ? ready.body : null,
    status: isStatus(status.body) ? status.body : null,
  };
}

