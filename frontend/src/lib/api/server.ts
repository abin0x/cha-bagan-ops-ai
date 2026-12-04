import "server-only";
import { cookies } from "next/headers";
import { API_ORIGIN, FORWARDED_COOKIES, READ_TIMEOUT_MS } from "./config";
import { adaptOrInvalid, type Validator } from "./adapt";
import type {
  AgentView,
  BackendDatasets,
  BackendSlo,
  EntityHistory,
  HistoryFeed,
  ObservationsView,
  RevisionList,
  ScenarioRef,
  ServiceDirectory,
  SloView,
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
async function read<T>(path: string, validate: Validator<T>): Promise<ReadResult<T>> {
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
    res = await fetch(`${API_ORIGIN}${path}`, {
      cache: "no-store",
      headers: { accept: "application/json", ...(cookieHeader ? { cookie: cookieHeader } : {}) },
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
export const getServices = () => read<ServiceDirectory>("/services", v.services);
export const getScenarios = () => read<{ scenarios: ScenarioRef[] }>("/scenarios", v.scenarios);
export const getSlo = (scenario: string, declaredHistory: boolean) => read<SloView>(`/slo${q({ scenario, declared_history: declaredHistory ? "1" : undefined })}`, v.slo);
export const getObservations = (scenario: string) => read<ObservationsView>(`/observations${q({ scenario })}`, v.observations);
export const getRevisions = (f: { repository?: string; object?: string }) => read<RevisionList>(`/revisions${q(f)}`, v.revisions);
export const getHistory = (f: { type?: string; actor?: string }) => read<HistoryFeed>(`/history${q({ ...f, limit: "300" })}`, v.historyFeed);
export const getEntityHistory = (id: string) => read<EntityHistory>(`/history/${encodeURIComponent(id)}`, v.entityHistory);
/* Django backend (backend/entrypoints/api/slo.py). Paths keep the backend’s own /api prefix. */
export const getBackendDatasets = () => read<BackendDatasets>("/api/datasets", v.backendDatasets);
export const getBackendSlo = (datasetId: string, f: { objective?: string; asOf?: string }) => {
  const [set, name] = datasetId.split("/");
  return read<BackendSlo>(`/api/datasets/${encodeURIComponent(set ?? "")}/${encodeURIComponent(name ?? "")}/slo${q({ objective: f.objective, as_of: f.asOf })}`, v.backendSlo);
};
export const getAgent = () => read<AgentView>("/agent", v.agent);
