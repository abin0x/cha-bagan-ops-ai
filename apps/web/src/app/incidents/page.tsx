import type { Metadata } from "next";
import { IncidentQueue } from "@/features/incidents/IncidentQueue";
import { readQueue } from "@/lib/api/server";
import { getFixtureQueue } from "@/lib/fixtures";
import { single, sourceMode, type SearchParams } from "../request-scope";

export const metadata: Metadata = { title: "Incidents" };

export default async function IncidentsPage({ searchParams }: { searchParams: SearchParams }) {
  const query = await searchParams;
  const mode = sourceMode(query);
  const read = mode === "fixture" ? { ok: true as const, data: getFixtureQueue() } : await readQueue();
  return (
    <>
    <IncidentQueue
      incidents={read.ok ? read.data.incidents : []}
      observedAt={read.ok ? read.data.observedAt : undefined}
      source={read.ok ? read.data.source : undefined}
      error={read.ok ? undefined : read.message}
      statusCode={read.ok ? undefined : read.status}
      mode={mode}
      search={single(query, "q")}
      status={single(query, "status")}
      scope={single(query, "scope")}
    />
    {!read.ok && read.status === 401 && process.env.CHA_ENABLE_TEST_SESSIONS === "1" && (
      <form className="demo-sessions" method="post" action="/api/demo/session/browser">
        <label htmlFor="demo-role">Seeded test session</label>
        <select name="role" id="demo-role" defaultValue="sre">
          <option value="sre">Farzana Noor · SRE</option>
          <option value="platform">Tahmid Islam · Platform engineer</option>
          <option value="owner">Nayma Rahman · Service owner</option>
          <option value="viewer">Rafi Hasan · Engineering manager</option>
        </select>
        <button type="submit">Open test session</button>
      </form>
    )}
    </>
  );
}
