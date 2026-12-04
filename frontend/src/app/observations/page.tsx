import type { Metadata } from "next";
import { chooseDataset, DatasetPicker } from "@/components/DatasetPicker";
import { ReadFailure } from "@/components/StateMessage";
import { PageHeader } from "@/components/ui/Page";
import { ObservationsExplorer } from "@/features/observations/ObservationsExplorer";
import { getContractObservations } from "@/lib/api/server";

export const metadata: Metadata = { title: "Observations" };

const TABS = ["requests", "metrics", "logs", "traces"] as const;
export type ObsTab = (typeof TABS)[number];

export default async function ObservationsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const choice = await chooseDataset(sp);
  const tab = (TABS as readonly string[]).includes(String(sp.tab)) ? (sp.tab as ObsTab) : "requests";
  const focus = typeof sp.id === "string" ? sp.id : null;
  const r = choice.dataset ? await getContractObservations(choice.dataset) : null;
  return (
    <div className="stack" data-testid="observations-page">
      <PageHeader
        title="Observations"
        description="Request observations, metric series, proxy log lines and trace spans of the selected dataset, exactly as stored. Evidence IDs are the ones attributions cite."
        endpoints={["GET /observations?dataset={id}"]}
      />
      <DatasetPicker action="/observations" choice={choice} keep={{ tab }} />
      {!r ? (
        <p className="small muted">The backend lists no dataset.</p>
      ) : r.ok ? (
        <ObservationsExplorer o={r.data} tab={tab} focus={focus} />
      ) : (
        <ReadFailure result={r} what={`observations for ${choice.dataset}`} />
      )}
    </div>
  );
}
