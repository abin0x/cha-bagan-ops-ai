import type { Metadata } from "next";
import Link from "next/link";
import { ReadFailure } from "@/components/StateMessage";
import { PageHeader, ui } from "@/components/ui/Page";
import { BackendSloView } from "@/features/slo/BackendSloView";
import { ServiceSlos } from "@/features/slo/ServiceSlos";
import { SloWorkbench } from "@/features/slo/SloWorkbench";
import styles from "@/features/slo/slo.module.css";
import { getBackendDatasets, getBackendServices, getBackendSlo, getScenarios, getSlo } from "@/lib/api/server";

export const metadata: Metadata = { title: "SLO & error budget" };

const str = (v: string | string[] | undefined) => (typeof v === "string" ? v.trim() : "");

export default async function SloPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const source = sp.source === "model" ? "model" : "backend";

  const tabs = (
    <div className={styles.source}>
      <div className={ui.seg} role="group" aria-label="Evaluation source">
        <Link href="/slo" aria-current={source === "backend" ? "page" : undefined} data-testid="source-backend">
          Backend engine
        </Link>
        <Link href="/slo?source=model" aria-current={source === "model" ? "page" : undefined} data-testid="source-model">
          Workbench (objective &amp; history)
        </Link>
      </div>
      <span className={`xs muted ${styles.sourceNote}`}>
        {source === "backend" ? "Django core, backend/core/slo/engine.py. The console formats only." : "Console projection with saved objective changes and declared history."}
      </span>
    </div>
  );

  if (source === "model") {
    const scenario = typeof sp.scenario === "string" && /^[A-H]$/.test(sp.scenario) ? sp.scenario : "A";
    const declared = sp.history === "declared";
    const [r, list] = await Promise.all([getSlo(scenario, declared), getScenarios()]);
    return (
      <div className="stack" data-testid="slo-page">
        <PageHeader
          title="SLO & error budget"
          description="The user-visible indicator computed from stored request observations at gateway-edge, with every exclusion counted separately and the burn rate taken from a long and a short window together. Change the objective and everything recomputes from the same data."
          endpoints={["GET /slo", "PUT /slo"]}
        />
        {tabs}
        {r.ok ? <SloWorkbench s={r.data} scenarios={list.ok ? list.data.scenarios.filter((x) => x.part === "I") : []} declared={declared} /> : <ReadFailure result={r} what="SLO projection" />}
      </div>
    );
  }

  const objective = str(sp.objective);
  const asOf = str(sp.as_of);
  const list = await getBackendDatasets();
  const ids = list.ok ? list.data.datasets : [];
  const wanted = str(sp.dataset);
  const dataset = wanted || ids.find((id) => id === "corrected/scenario-A") || ids[0] || "corrected/scenario-A";
  const [r, perService] = await Promise.all([getBackendSlo(dataset, { objective: objective || undefined, asOf: asOf || undefined }), getBackendServices(dataset)]);

  return (
    <div className="stack" data-testid="slo-page">
      <PageHeader
        title="SLO & error budget"
        description="The indicator, its exclusions and the multi-window burn ladder exactly as the backend computes them from stored telemetry. Try another objective or an earlier moment: the same data is evaluated again, nothing is ingested."
        endpoints={["GET /api/datasets", "GET /api/datasets/{set}/{name}/slo", "GET /api/datasets/{set}/{name}/services"]}
      />
      {tabs}
      {!list.ok ? (
        <ReadFailure result={list} what="backend datasets" />
      ) : r.ok ? (
        <>
          <BackendSloView r={r.data} datasets={ids} objectiveInput={objective} asOfInput={asOf} />
          {perService.ok ? <ServiceSlos datasetId={perService.data.dataset_id} services={perService.data.services} /> : <ReadFailure result={perService} what={`services for ${dataset}`} />}
        </>
      ) : (
        <ReadFailure result={r} what={`SLO for ${dataset}`}>
          <p className="small">
            <Link href={`/slo?dataset=${encodeURIComponent(dataset)}`}>Evaluate {dataset} with the configured objective</Link>
          </p>
        </ReadFailure>
      )}
    </div>
  );
}
