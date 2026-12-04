import "server-only";

import { readApi } from "@/lib/api/server";
import { replayFixtures } from "./fixtures";
import type { ReplayRun, ViewMode } from "./model";

export async function readReplays(mode: ViewMode) {
  if (mode === "fixture") return { ok: true as const, data: replayFixtures };
  const result = await readApi<{ runs: ReplayRun[] }>("/replays");
  if (!result.ok) return result;
  if (!Array.isArray(result.data.runs)) {
    return { ok: false as const, status: 502, message: "FastAPI returned an invalid replay index." };
  }
  return { ok: true as const, data: result.data.runs };
}
