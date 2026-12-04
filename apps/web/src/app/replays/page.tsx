import type { Metadata } from "next";
import { ReadUnavailable } from "@/components/RouteState";
import { readReplays } from "@/features/replays/data";
import { ReplayList } from "@/features/replays/ReplayList";
import { single, sourceMode, type SearchParams } from "../request-scope";

export const metadata: Metadata = { title: "Replays" };

export default async function ReplaysPage({ searchParams }: { searchParams: SearchParams }) {
  const query = await searchParams;
  const mode = sourceMode(query);
  const result = await readReplays(mode);
  if (!result.ok) return <ReadUnavailable label="Replays" status={result.status} message={result.message} fixtureHref="/replays?mode=fixture" />;
  return <ReplayList runs={result.data} mode={mode} filters={{ case: single(query, "case"), profile: single(query, "profile"), seed: single(query, "seed"), clock: single(query, "clock") }} />;
}
