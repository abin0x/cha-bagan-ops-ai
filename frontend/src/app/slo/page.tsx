import type { Metadata } from "next";
import Link from "next/link";
import { chooseDataset } from "@/components/DatasetPicker";
import { ReadFailure } from "@/components/StateMessage";
import { PageHeader } from "@/components/ui/Page";
import { BackendSloView } from "@/features/slo/BackendSloView";
import { ServiceSlos } from "@/features/slo/ServiceSlos";
import { SloPolicy } from "@/features/slo/SloPolicy";
import { getBackendServices, getBackendSlo, getContractSlo } from "@/lib/api/server";

export const metadata: Metadata = { title: "SLO & error budget" };

const str = (v: string | string[] | undefined) => (typeof v === "string" ? v.trim() : "");

export default async function SloPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const objective = str(sp.objective);
  const asOf = str(sp.as_of);
  const choice = await chooseDataset(sp);
  const dataset = choice.dataset;

  const [policy, r, perService] = await Promise.all([
    getContractSlo(undefined, objective || undefined),
    dataset ? getBackendSlo(dataset, { objective: objective || undefined, asOf: asOf || undefined }) : null,
    dataset ? getBackendServices(dataset) : null,
  ]);

  return (
    <div className="stack" data-testid="slo-page">
      <PageHeader
        title="SLO & error budget"
        description="The indicator, its exclusions and the multi-window burn ladder exactly as the backend computes them from stored telemetry. Try another objective or an earlier moment: the same data is evaluated again, nothing is ingested."
        endpoints={["GET /slo", "GET /api/datasets/{set}/{name}/slo", "GET /api/datasets/{set}/{name}/services"]}
      />
      {!choice.listed || !dataset ? (
        <p className="small muted" role="status">
          The backend lists no dataset, so there is nothing to evaluate.
        </p>
      ) : r && r.ok ? (
        <BackendSloView r={r.data} datasets={choice.ids} objectiveInput={objective} asOfInput={asOf} />
      ) : r ? (
        <ReadFailure result={r} what={`SLO for ${dataset}`}>
          <p className="small">
            <Link href={`/slo?dataset=${encodeURIComponent(dataset)}`}>Evaluate {dataset} with the configured objective</Link>
          </p>
        </ReadFailure>
      ) : null}
      {policy.ok ? <SloPolicy p={policy.data} /> : <ReadFailure result={policy} what="SLO policy" />}
      {perService ? (
        perService.ok ? (
          <ServiceSlos datasetId={perService.data.dataset_id} services={perService.data.services} />
        ) : (
          <ReadFailure result={perService} what={`services for ${dataset}`} />
        )
      ) : null}
    </div>
  );
}
