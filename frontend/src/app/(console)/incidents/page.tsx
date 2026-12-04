import type { Metadata } from "next";
import { Suspense } from "react";
import { IncidentQueue } from "@/features/incidents/IncidentQueue";
import { parseStatus } from "@/features/incidents/queueFilters";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { PageHeader } from "@/components/ui/Page";
import { listIncidents } from "@/lib/api/server";

export const metadata: Metadata = { title: "Incidents" };

type SP = Promise<Record<string, string | string[] | undefined>>;
const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] ?? "" : v ?? "");

export default async function IncidentsPage({ searchParams }: { searchParams: SP }) {
  const sp = await searchParams;
  const list = await listIncidents();
  return (
    <div className="stack">
      <PageHeader title="Incidents" description="Open incidents ranked by customer impact, with the next decision each one is waiting on." endpoints={["GET /incidents"]} />
      {list.ok ? (
        <Suspense>
          <IncidentQueue list={list.data} status={parseStatus(sp.status)} q={one(sp.q)} service={one(sp.service)} />
        </Suspense>
      ) : (
        <ReadFailure result={list} what="incident queue" />
      )}
    </div>
  );
}
