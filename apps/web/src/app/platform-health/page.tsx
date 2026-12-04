import type { Metadata } from "next";
import { ReadUnavailable } from "@/components/RouteState";
import { readPlatformHealth } from "@/features/platform-health/data";
import { PlatformHealth } from "@/features/platform-health/PlatformHealth";
import { single, sourceMode, type SearchParams } from "../request-scope";

export const metadata: Metadata = { title: "Platform health" };

export default async function PlatformHealthPage({ searchParams }: { searchParams: SearchParams }) {
  const query = await searchParams;
  const mode = sourceMode(query);
  const result = await readPlatformHealth(mode);
  if (!result.ok) return <ReadUnavailable label="Platform health" status={result.status} message={result.message} fixtureHref="/platform-health?mode=fixture" />;
  return <PlatformHealth health={result.data} mode={mode} checkId={single(query, "check")} />;
}
