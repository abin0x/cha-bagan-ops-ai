import type { CommandInput, CommandReceipt, IncidentProjection, QueueProjection } from "../models";

/** The adapter's OpenAPI operation IDs and the projection DTOs checked at the boundary. */
export interface Operations {
  listIncidents: { response: QueueProjection };
  getIncident: { response: IncidentProjection };
  submitIncidentCommand: { body: CommandInput; response: CommandReceipt };
  getIncidentCommand: { response: CommandReceipt };
}

export type ApiRead<T> =
  | { ok: true; data: T }
  | { ok: false; status: number; message: string };

export function incidentPath(id: string) {
  return `/incidents/${encodeURIComponent(id)}`;
}

export function commandPath(id: string, key?: string) {
  const base = `${incidentPath(id)}/commands`;
  return key === undefined ? base : `${base}/${encodeURIComponent(key)}`;
}

function errorDetail(body: unknown): string | null {
  if (typeof body !== "object" || body === null) return null;
  if ("detail" in body && typeof body.detail === "string") return body.detail;
  if ("message" in body && typeof body.message === "string") return body.message;
  return null;
}

type BoundaryCheck<T> = (value: unknown) => value is T;

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export const isIncident: BoundaryCheck<IncidentProjection> = (value): value is IncidentProjection =>
  record(value) &&
  typeof value.id === "string" &&
  Number.isSafeInteger(value.sequence) &&
  typeof value.csrfToken === "string" &&
  record(value.source) &&
  record(value.permissions) &&
  Array.isArray(value.permissions.capabilities) &&
  record(value.impact) &&
  record(value.findings) &&
  record(value.plan) &&
  record(value.verification) &&
  Array.isArray(value.evidence) &&
  Array.isArray(value.events) &&
  Array.isArray(value.trajectory) &&
  Array.isArray(value.evaluation);

export const isQueue: BoundaryCheck<QueueProjection> = (value): value is QueueProjection =>
  record(value) &&
  record(value.source) &&
  typeof value.observedAt === "string" &&
  Array.isArray(value.incidents) &&
  value.incidents.every(incident => record(incident) && typeof incident.id === "string");

export const isReceipt: BoundaryCheck<CommandReceipt> = (value): value is CommandReceipt =>
  record(value) &&
  typeof value.id === "string" &&
  (value.state === "acknowledged" || value.state === "applied" || value.state === "refused") &&
  Number.isSafeInteger(value.sequence) &&
  typeof value.duplicate === "boolean" &&
  typeof value.message === "string" &&
  (typeof value.effectId === "string" || value.effectId === null);

export async function interpretResponse<T>(response: Response, validate?: BoundaryCheck<T>): Promise<ApiRead<T>> {
  const body: unknown = await response.json().catch(() => null);
  if (response.ok) {
    if (body === null || (validate && !validate(body))) {
      return { ok: false, status: 502, message: "The API returned an unreadable projection." };
    }
    return { ok: true, data: body as T };
  }
  return {
    ok: false,
    status: response.status,
    message: errorDetail(body) ?? `The API returned status ${response.status}.`,
  };
}
