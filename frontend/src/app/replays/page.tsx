import type { Metadata } from "next";
import { ReadFailure } from "@/components/StateMessage";
import { ReplayList } from "@/features/replays/ReplayList";
import { listReplays } from "@/lib/api/server";

export const metadata: Metadata = { title: "Replays" };

export default async function ReplaysPage() {
  const r = await listReplays();
  return (
    <div className="stack">
      <h1>Replays</h1>
      <p className="small muted">
        A replay is an isolated, read-only snapshot. Playback and comparison issue no live command. Expected answers are never shown in the investigation view.
      </p>
      {r.ok ? <ReplayList data={r.data} /> : <ReadFailure result={r} what="replay runs" />}
    </div>
  );
}
