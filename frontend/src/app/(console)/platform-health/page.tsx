import type { Metadata } from "next";
import { AutoRefresh } from "@/components/feedback/AutoRefresh";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { PageHeader } from "@/components/ui/Page";
import { BackendPanel } from "@/features/platform-health/BackendPanel";
import { HealthView } from "@/features/platform-health/HealthView";
import { getPlatformHealth, probeBackend } from "@/lib/api/server";

export const metadata: Metadata = { title: "Platform health" };

export default async function PlatformHealthPage() {
  const [h, backend] = await Promise.all([getPlatformHealth(), probeBackend()]);
  return (
    <div className="stack">
      <PageHeader
        title="Platform health"
        description="Is the console itself healthy?"
        endpoints={["GET /healthz", "GET /readyz", "GET /status"]}
      />
      <AutoRefresh />
      <BackendPanel p={backend} />
      {h.ok ? <HealthView h={h.data} /> : <ReadFailure result={h} what="platform health" />}
    </div>
  );
}
