import { notFound } from "next/navigation";
import { ReadUnavailable } from "@/components/RouteState";
import { IncidentWorkspace } from "@/features/incidents/IncidentWorkspace";
import { readIncident } from "@/lib/api/server";
import { getFixtureIncident } from "@/lib/fixtures";
import { single, sourceMode, type SearchParams } from "../../request-scope";

export default async function IncidentPage({ params, searchParams }: {
  params: Promise<{ incidentId: string }>;
  searchParams: SearchParams;
}) {
  const [{ incidentId }, query] = await Promise.all([params, searchParams]);
  const mode = sourceMode(query);
  const evidenceId = single(query, "evidence");
  const scope = single(query, "scope");
  if (mode === "fixture") {
    const incident = getFixtureIncident(incidentId);
    if (!incident) notFound();
    return <IncidentWorkspace incident={incident} mode={mode} evidenceId={evidenceId} scope={scope} readOnly />;
  }
  const result = await readIncident(incidentId);
  if (!result.ok) {
    if (result.status === 404) notFound();
    return <ReadUnavailable label="Incident" status={result.status} message={result.message} fixtureHref="/incidents?mode=fixture" />;
  }
  return <IncidentWorkspace incident={result.data} mode={mode} evidenceId={evidenceId} scope={scope} />;
}
