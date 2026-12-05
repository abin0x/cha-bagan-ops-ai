import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { notFound } from "next/navigation";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { IncidentWorkspace } from "@/features/incidents/workspace/IncidentWorkspace";
import { getEvidence, getIncident } from "@/lib/api/server";
import { djangoMode, getDjangoIncident, getDjangoOperator } from "@/lib/django/server";
import { IncidentView, MerchantIncidentView } from "@/features/django/IncidentView";
import { SignInPrompt } from "@/features/django/SignInPrompt";

type Params = Promise<{ incidentId: string }>;
type SP = Promise<Record<string, string | string[] | undefined>>;

export async function generateMetadata({ params }: { params: Params }): Promise<Metadata> {
  const { incidentId } = await params;
  return { title: incidentId };
}

export default async function IncidentPage({ params, searchParams }: { params: Params; searchParams: SP }) {
  const { incidentId } = await params;
  const sp = await searchParams;
  if (djangoMode()) return <DjangoIncident id={incidentId} />;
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

/** CHABAGAN_API_MODE=django: GET /incidents/<id>; the backend's capabilities decide which commands show. */
async function DjangoIncident({ id }: { id: string }) {
  const operator = await getDjangoOperator();
  if (!operator.signedIn) return <SignInPrompt next={`/incidents/${id}`} />;
  const incident = await getDjangoIncident(id);
  return (
    <div className="stack">
      <nav aria-label="Breadcrumb" className="small">
        <Link href="/incidents">← Incidents</Link>
      </nav>
      {incident.ok ? (
        incident.data.merchant_readonly ? <MerchantIncidentView incident={incident.data} /> :
          <IncidentView incident={incident.data} fetchedAt={incident.fetchedAt} />
      ) : <ReadFailure result={incident} what={`incident ${id}`} />}
    </div>
  );
}
