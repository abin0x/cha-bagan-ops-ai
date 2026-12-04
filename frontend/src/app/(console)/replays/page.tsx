import type { Metadata } from "next";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { PageHeader } from "@/components/ui/Page";
import { ReplayList } from "@/features/replays/ReplayList";
import { listReplays } from "@/lib/api/server";

export const metadata: Metadata = { title: "Replays" };

export default async function ReplaysPage() {
  const r = await listReplays();
  return (
    <div className="stack">
      <PageHeader title="Replays" description="Isolated, read-only snapshots of recorded runs. Playback and comparison never send a live command." endpoints={["GET /replays", "GET /replays/compare"]} />
      {r.ok ? <ReplayList data={r.data} /> : <ReadFailure result={r} what="replay runs" />}
    </div>
  );
}
