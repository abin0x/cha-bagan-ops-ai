import "server-only";

import { readApi } from "@/lib/api/server";
import { platformHealthFixture } from "./fixtures";
import type { PlatformHealthProjection, ViewMode } from "./model";

export async function readPlatformHealth(mode: ViewMode) {
  if (mode === "fixture") return { ok: true as const, data: platformHealthFixture };
  const result = await readApi<PlatformHealthProjection>("/health");
  if (!result.ok) return result;
  if (!Array.isArray(result.data.checks) || !Array.isArray(result.data.alerts)) {
    return { ok: false as const, status: 502, message: "FastAPI did not publish the commander health projection." };
  }
  return result;
}
