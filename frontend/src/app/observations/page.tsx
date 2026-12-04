import type { Metadata } from "next";
import { ReadFailure } from "@/components/StateMessage";
import { PageHeader } from "@/components/ui/Page";
import { ObservationsExplorer } from "@/features/observations/ObservationsExplorer";
import { getObservations, getScenarios } from "@/lib/api/server";

export const metadata: Metadata = { title: "Observations" };

const TABS = ["requests", "metrics", "logs", "traces", "context"] as const;
export type ObsTab = (typeof TABS)[number];

export default async function ObservationsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const scenario = typeof sp.scenario === "string" && /^[A-H]$/.test(sp.scenario) ? sp.scenario : "A";
  const tab = (TABS as readonly string[]).includes(String(sp.tab)) ? (sp.tab as ObsTab) : "requests";
  const focus = typeof sp.id === "string" ? sp.id : null;
  const [r, list] = await Promise.all([getObservations(scenario), getScenarios()]);
  return (
    <div className="stack" data-testid="observations-page">
      <PageHeader
        title="Observations"
        description="Request observations, metric series, proxy log lines and trace spans for the window, exactly as stored. Evidence IDs (MET-, LOG-, SPN-) are the ones attributions cite."
        endpoints={["GET /observations"]}
      />
      {r.ok ? <ObservationsExplorer o={r.data} tab={tab} focus={focus} scenarios={list.ok ? list.data.scenarios.filter((x) => x.part === "I") : []} /> : <ReadFailure result={r} what="observations" />}
    </div>
  );
}
