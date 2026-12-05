import type { Metadata } from "next";
import { Suspense } from "react";
import { AutoRefresh } from "@/components/feedback/AutoRefresh";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { Time } from "@/components/ui/Time";
import { DatasetTriage, TriageSkeleton } from "@/features/overview/DatasetTriage";
import { OverviewDashboard } from "@/features/overview/OverviewDashboard";
import { OverviewFilters } from "@/features/overview/OverviewFilters";
import styles from "@/features/overview/overview.module.css";
import { getOverview } from "@/lib/api/server";
import { djangoMode } from "@/lib/django/server";
import { SignInPrompt } from "@/features/django/SignInPrompt";
import type { OverviewRange } from "@/lib/api/types";

export const metadata: Metadata = { title: "Overview" };

const RANGES: OverviewRange[] = ["1h", "6h", "24h", "72h"];

export default async function OverviewPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const rawRange = typeof sp.range === "string" ? sp.range : "";
  const range: OverviewRange = (RANGES as string[]).includes(rawRange) ? (rawRange as OverviewRange) : "24h";
  const service = typeof sp.service === "string" ? sp.service : "";
  const set = typeof sp.set === "string" && sp.set ? sp.set : "corrected";
  const o = await getOverview(range, service);
  // Details stay folded until asked for; a filtered link (range/service) or ?details opens them.
  const detailsOpen = "details" in sp || "range" in sp || "service" in sp;

  return (
    <div className="stack" data-testid="overview">
      <div className={styles.pageHead}>
        <div>
          <h1>Overview</h1>
          <p className={styles.pageSub}>
            {o.ok ? (
              <>
                Payment journey · last {o.data.range} · updated <Time iso={o.data.observed_at} />
              </>
            ) : (
              "Payment journey reliability and what needs a decision"
            )}
          </p>
        </div>
      </div>
      {o.ok ? (
        <>
          <AutoRefresh everyMs={15000} />
          <OverviewDashboard
            o={o.data}
            detailsOpen={detailsOpen}
            filterable={!djangoMode()}
            filters={<OverviewFilters range={range} service={service || null} services={o.data.services} />}
          />
        </>
      ) : o.kind === "not-served" ? (
        <>
          <ReadFailure result={o} what="overview">
            <p className="small" style={{ marginTop: 6 }}>
              The traffic and incident aggregates come from <span className="mono">GET /overview</span>. Below, the same question is answered from what the backend does serve: one diagnosis per dataset.
            </p>
          </ReadFailure>
          <Suspense key={set} fallback={<TriageSkeleton />}>
            <DatasetTriage group={set} />
          </Suspense>
        </>
      ) : o.kind === "denied" && djangoMode() ? (
        <SignInPrompt next="/overview" what="the overview" />
      ) : (
        <ReadFailure result={o} what="overview" />
      )}
    </div>
  );
}
