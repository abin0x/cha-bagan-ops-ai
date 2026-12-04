import "server-only";

import { cookies } from "next/headers";
import { incidentPath, interpretResponse, isIncident, isQueue } from "./contract";
import type { ApiRead, Operations } from "./contract";

export type { ApiRead } from "./contract";

export async function readApi<T>(path: string, validate?: (value: unknown) => value is T): Promise<ApiRead<T>> {
  const origin = process.env.INTERNAL_API_ORIGIN;
  if (!origin) return { ok: false, status: 503, message: "The internal API address is unavailable." };

  const cookieName = process.env.SESSION_COOKIE_NAME ?? "chabagan_session";
  const session = (await cookies()).get(cookieName);
  if (!session) return { ok: false, status: 401, message: "An operator session is required to read live data." };

  try {
    const headers = new Headers({ Accept: "application/json" });
    headers.set("Cookie", `${cookieName}=${session.value}`);
    const response = await fetch(`${origin.replace(/\/$/, "")}${path}`, {
      cache: "no-store",
      headers,
      redirect: "error",
      signal: AbortSignal.timeout(8_000),
    });
    return await interpretResponse(response, validate);
  } catch {
    return { ok: false, status: 503, message: "FastAPI could not be reached. Try the live read again." };
  }
}

export function readQueue() {
  return readApi<Operations["listIncidents"]["response"]>("/incidents", isQueue);
}

export function readIncident(id: string) {
  return readApi<Operations["getIncident"]["response"]>(incidentPath(id), isIncident);
}
