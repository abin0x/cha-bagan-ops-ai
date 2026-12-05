import type { Metadata } from "next";
import { Suspense } from "react";
import { IncidentQueue } from "@/features/incidents/IncidentQueue";
import { OperatorHandoff } from "@/features/incidents/OperatorHandoff";
import { parseStage, parseStatus } from "@/features/incidents/queueFilters";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { PageHeader } from "@/components/ui/Page";
import { getBackendDatasets, listIncidents } from "@/lib/api/server";
import { djangoMode, getDjangoOperator, listDjangoIncidents } from "@/lib/django/server";
import { IncidentList } from "@/features/django/IncidentList";
import { StartInvestigation } from "@/features/django/StartInvestigation";
import { SignInPrompt } from "@/features/django/SignInPrompt";

export const metadata: Metadata = { title: "Incidents" };

type SP = Promise<Record<string, string | string[] | undefined>>;
const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] ?? "" : v ?? "");

export default async function IncidentsPage({ searchParams }: { searchParams: SP }) {
  const sp = await searchParams;
  if (djangoMode()) return <DjangoIncidents />;
  const list = await listIncidents();
  return (
    <div className="stack">
      <PageHeader title="Incidents" description="Worst customer impact first, with the decision each one needs." endpoints={["GET /incidents"]} />
      {list.ok ? (
        <Suspense>
          <IncidentQueue list={list.data} status={parseStatus(sp.status)} q={one(sp.q)} service={one(sp.service)} stage={parseStage(sp.stage)} />
        </Suspense>
      ) : (
        <>
          <ReadFailure result={list} what="incident queue" />
          {list.kind === "denied" || list.kind === "not-served" ? <OperatorHandoff /> : null}
        </>
      )}
    </div>
  );
}

/** CHABAGAN_API_MODE=django: GET /incidents from the backend, and POST /incidents for an SRE. */
async function DjangoIncidents() {
  const operator = await getDjangoOperator();
  if (!operator.signedIn) return <SignInPrompt next="/incidents" />;
  const isSre = operator.roles.includes("sre");
  const [list, datasets] = await Promise.all([listDjangoIncidents(), isSre ? getBackendDatasets() : Promise.resolve(null)]);
  return (
    <div className="stack">
      <PageHeader title="Incidents" description="Each one from investigation to close, as the backend records it." endpoints={["GET /incidents", ...(isSre ? ["POST /incidents", "GET /api/datasets"] : [])]} />
      {isSre ? datasets?.ok ? <StartInvestigation datasets={datasets.data.datasets} /> : datasets ? <ReadFailure result={datasets} what="dataset list" /> : null : null}
      {list.ok ? <IncidentList list={list.data} /> : <ReadFailure result={list} what="incident list" />}
    </div>
  );
}
