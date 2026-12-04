import type { Metadata } from "next";
import { AutoRefresh } from "@/components/AutoRefresh";
import { ReadFailure } from "@/components/StateMessage";
import { HealthView } from "@/features/platform-health/HealthView";
import { getPlatformHealth } from "@/lib/api/server";

export const metadata: Metadata = { title: "Platform health" };

export default async function PlatformHealthPage() {
  const h = await getPlatformHealth();
  return (
    <div className="stack">
      <h1>Platform health</h1>
      <p className="small muted">The commander’s own health, separate from the monitored payment journey. Evidence and manual review stay usable when the model is unavailable.</p>
      <AutoRefresh />
      {h.ok ? <HealthView h={h.data} /> : <ReadFailure result={h} what="platform health" />}
    </div>
  );
}
