import { notFound } from "next/navigation";
import { ReadUnavailable } from "@/components/RouteState";
import { readReplays } from "@/features/replays/data";
import { ReplayTimeline } from "@/features/replays/ReplayTimeline";
import { getFixtureIncident } from "@/lib/fixtures";
import { single, sourceMode, type SearchParams } from "../../request-scope";

export default async function ReplayPage({ params, searchParams }: { params: Promise<{ runId: string }>; searchParams: SearchParams }) {
  const [{ runId }, query] = await Promise.all([params, searchParams]);
  const mode = sourceMode(query);
  const result = await readReplays(mode);
  if (!result.ok) return <ReadUnavailable label="Replay" status={result.status} message={result.message} fixtureHref="/replays?mode=fixture" />;
  const run = result.data.find((item) => item.id === runId);
  if (!run) notFound();
  const incident = mode === "fixture" && run.incidentId ? getFixtureIncident(run.incidentId) : undefined;
  return <ReplayTimeline run={run} mode={mode} incident={incident ?? undefined} position={single(query, "position")} evidenceId={single(query, "evidence")} />;
}
