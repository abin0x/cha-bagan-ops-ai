import { commandPath, incidentPath, interpretResponse, isIncident, isReceipt } from "./contract";
import type { ApiRead, Operations } from "./contract";

export type { ApiRead } from "./contract";

async function request<T>(
  path: string,
  validate: (value: unknown) => value is T,
  options: RequestInit = {},
): Promise<ApiRead<T>> {
  try {
    const headers = new Headers(options.headers);
    headers.set("Accept", "application/json");
    const response = await fetch(`/api${path}`, {
      ...options,
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      headers,
    });
    return await interpretResponse(response, validate);
  } catch {
    return {
      ok: false,
      status: 0,
      message: options.signal?.aborted ? "The request was cancelled." : "The API connection was interrupted.",
    };
  }
}

export function pollIncident(id: string, signal?: AbortSignal) {
  return request<Operations["getIncident"]["response"]>(incidentPath(id), isIncident, { signal });
}

export function readCommand(id: string, key: string, signal?: AbortSignal) {
  return request<Operations["getIncidentCommand"]["response"]>(commandPath(id, key), isReceipt, { signal });
}

interface SubmitOptions {
  csrfToken: string;
  idempotencyKey: string;
  signal?: AbortSignal;
}

export function submitCommand(id: string, input: Operations["submitIncidentCommand"]["body"], options: SubmitOptions) {
  return request<Operations["submitIncidentCommand"]["response"]>(commandPath(id), isReceipt, {
    method: "POST",
    signal: options.signal,
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
      "Idempotency-Key": options.idempotencyKey,
    },
    body: JSON.stringify(input),
  });
}
