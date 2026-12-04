import type { Metadata } from "next";
import { AutoRefresh } from "@/components/feedback/AutoRefresh";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { SourceBadge } from "@/components/ui/StatusTags";
import { Time } from "@/components/ui/Time";
import { OverviewDashboard } from "@/features/overview/OverviewDashboard";
import { OverviewFilters } from "@/features/overview/OverviewFilters";
import styles from "@/features/overview/overview.module.css";
import { getOverview } from "@/lib/api/server";
import type { OverviewRange } from "@/lib/api/types";

export const metadata: Metadata = { title: "Overview" };

const RANGES: OverviewRange[] = ["1h", "6h", "24h", "72h"];

export default async function OverviewPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const rawRange = typeof sp.range === "string" ? sp.range : "";
  const range: OverviewRange = (RANGES as string[]).includes(rawRange) ? (rawRange as OverviewRange) : "24h";
  const service = typeof sp.service === "string" ? sp.service : "";
  const o = await getOverview(range, service);

  return (
    <div className="stack" data-testid="overview">
      <div className={styles.pageHead}>
        <div>
          <h1>Reliability overview</h1>
          <p className={styles.pageSub}>
            {o.ok ? (
              <>
                Last {o.data.range} · {o.data.bucket_minutes}-minute buckets · observed <Time iso={o.data.observed_at} tz />
              </>
            ) : (
              "Payment journey reliability, incident load and agent activity"
            )}
          </p>
        </div>
        {o.ok ? <SourceBadge profile={o.data.source_profile} /> : null}
      </div>
      <OverviewFilters range={range} service={service || null} services={o.ok ? o.data.services : []} />
      <AutoRefresh everyMs={15000} />
      {o.ok ? <OverviewDashboard o={o.data} /> : <ReadFailure result={o} what="overview" />}
    </div>
  );
}
