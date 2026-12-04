/**
 * The single DTO → view-model boundary.
 *
 * Until the Django backend publishes its schema, the API projections are expected
 * to match ./types.ts. These validators check the structural fields every
 * screen depends on, so a contract drift renders an explicit "invalid
 * projection" state instead of a misleading screen. When generated DTOs exist,
 * map them here and keep components unchanged.
 */
import type { ReadResult } from "./types";

export type Validator<T> = (body: unknown) => body is T;

type Rec = Record<string, unknown>;
const isRec = (x: unknown): x is Rec => typeof x === "object" && x !== null && !Array.isArray(x);
const has = (x: unknown, keys: string[]): boolean => isRec(x) && keys.every((k) => k in x);

export function adaptOrInvalid<T>(body: unknown, validate: Validator<T>, fetchedAt: string): ReadResult<T> {
  if (validate(body)) return { ok: true, data: body, fetchedAt };
  return { ok: false, kind: "invalid", status: 200, message: "The API returned a projection that does not match the console contract.", fetchedAt };
}

export const session = (b: unknown): b is import("./types").Session => has(b, ["actor", "role", "role_label", "kill_switch"]);
export const incidentList = (b: unknown): b is import("./types").IncidentList => has(b, ["items", "observed_at"]) && Array.isArray((b as Rec).items);
export const incidentDetail = (b: unknown): b is import("./types").IncidentDetail =>
  has(b, ["id", "version", "lifecycle", "attribution", "impact", "findings", "events", "capabilities"]) &&
  has((b as Rec).impact, ["measures", "burn_tiers", "window"]);
export const evidence = (b: unknown): b is import("./types").EvidenceRecord => has(b, ["id", "type", "query", "range", "result_summary"]);
export const replayList = (b: unknown): b is import("./types").ReplayList => has(b, ["runs"]) && Array.isArray((b as Rec).runs);
export const replayDetail = (b: unknown): b is import("./types").ReplayDetail => has(b, ["run", "snapshot", "positions"]);
export const compare = (b: unknown): b is import("./types").CompareResult => has(b, ["left", "right", "aligned", "rows"]);
export const platformHealth = (b: unknown): b is import("./types").PlatformHealth => has(b, ["components", "alerts", "worker"]);
export const overview = (b: unknown): b is import("./types").Overview => has(b, ["kpis", "series", "slos", "lifecycle"]) && Array.isArray((b as Rec).series);
export const backendDatasets = (b: unknown): b is import("./types").BackendDatasets => has(b, ["datasets"]) && Array.isArray((b as Rec).datasets);
export const backendSlo = (b: unknown): b is import("./types").BackendSlo =>
  has(b, ["dataset_id", "objective_text", "raw", "indicator", "exclusions", "ladder", "timeline"]) && has((b as Rec).ladder, ["tiers", "firing"]);
export const backendServices = (b: unknown): b is import("./types").BackendServices => has(b, ["dataset_id", "services"]) && Array.isArray((b as Rec).services);
export const historyFeed = (b: unknown): b is import("./types").HistoryFeed => has(b, ["items", "types", "total"]);
export const entityHistory = (b: unknown): b is import("./types").EntityHistory => has(b, ["entity_id", "items"]);
export const agent = (b: unknown): b is import("./types").AgentView => has(b, ["config", "levels", "adapters", "usage", "guardrail_layers"]);

export const contractServices = (b: unknown): b is import("./types").ContractServices => has(b, ["dataset_id", "services", "edge_path"]) && Array.isArray((b as Rec).services);
export const contractRevisions = (b: unknown): b is import("./types").ContractRevisions => has(b, ["dataset_id", "revisions", "total"]) && Array.isArray((b as Rec).revisions);
export const contractSlo = (b: unknown): b is import("./types").ContractSlo => has(b, ["objective_text", "exclusions", "ladder", "tier_comparison"]) && Array.isArray((b as Rec).ladder);
export const contractObservations = (b: unknown): b is import("./types").ContractObservations => has(b, ["dataset_id", "requests", "metrics", "logs", "spans"]);
export const backendDiagnosis = (b: unknown): b is import("./types").BackendDiagnosis => has(b, ["dataset_id", "severity", "alert", "attribution", "amplification"]);
