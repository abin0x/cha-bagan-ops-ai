import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { notFound } from "next/navigation";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { IncidentWorkspace } from "@/features/incidents/workspace/IncidentWorkspace";
import { getEvidence, getIncident } from "@/lib/api/server";

type Params = Promise<{ incidentId: string }>;
type SP = Promise<Record<string, string | string[] | undefined>>;

export async function generateMetadata({ params }: { params: Params }): Promise<Metadata> {
  const { incidentId } = await params;
  return { title: incidentId };
}

export default async function IncidentPage({ params, searchParams }: { params: Params; searchParams: SP }) {
  const { incidentId } = await params;
  const sp = await searchParams;
  const evidenceId = typeof sp.evidence === "string" ? sp.evidence : null;

  // Incident and (for a directly opened evidence link) its evidence record, in parallel.
  const [incident, evidence] = await Promise.all([getIncident(incidentId), evidenceId ? getEvidence(incidentId, evidenceId) : Promise.resolve(null)]);

  if (!incident.ok) {
    if (incident.kind === "missing") notFound();
    return (
      <div className="stack">
        <p className="small"><Link href="/incidents">← Incidents</Link></p>
        <ReadFailure result={incident} what={`incident ${incidentId}`} />
      </div>
    );
  }

  return (
    <div className="stack">
      <nav aria-label="Breadcrumb" className="small">
        <Link href="/incidents">← Incidents</Link>
      </nav>
      <Suspense>
        <IncidentWorkspace initial={incident.data} fetchedAt={incident.fetchedAt} initialEvidence={evidence} mode="live" />
      </Suspense>
    </div>
  );
}
