import type { Metadata } from "next";
import { ReadUnavailable } from "@/components/RouteState";
import { readReplays } from "@/features/replays/data";
import { ReplayCompare } from "@/features/replays/ReplayCompare";
import { single, sourceMode, type SearchParams } from "../../request-scope";

export const metadata: Metadata = { title: "Compare replays" };

export default async function ComparePage({ searchParams }: { searchParams: SearchParams }) {
  const query = await searchParams;
  const mode = sourceMode(query);
  const result = await readReplays(mode);
  if (!result.ok) return <ReadUnavailable label="Replay comparison" status={result.status} message={result.message} fixtureHref="/replays/compare?mode=fixture&left=healthy&right=m" />;
  return <ReplayCompare runs={result.data} mode={mode} left={single(query, "left")} right={single(query, "right")} evidenceId={single(query, "evidence")} />;
}
