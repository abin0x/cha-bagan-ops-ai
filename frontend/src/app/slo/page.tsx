import type { Metadata } from "next";
import { ReadFailure } from "@/components/StateMessage";
import { PageHeader } from "@/components/ui/Page";
import { SloWorkbench } from "@/features/slo/SloWorkbench";
import { getScenarios, getSlo } from "@/lib/api/server";

export const metadata: Metadata = { title: "SLO & error budget" };

export default async function SloPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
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
      {r.ok ? (
        <SloWorkbench s={r.data} scenarios={list.ok ? list.data.scenarios.filter((x) => x.part === "I") : []} declared={declared} />
      ) : (
        <ReadFailure result={r} what="SLO projection" />
      )}
    </div>
  );
}
