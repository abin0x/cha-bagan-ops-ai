import type { Metadata } from "next";
import Link from "next/link";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { CompareView } from "@/features/replays/CompareView";
import { compareRuns } from "@/lib/api/server";

export const metadata: Metadata = { title: "Compare recoveries" };

type SP = Promise<Record<string, string | string[] | undefined>>;

export default async function ComparePage({ searchParams }: { searchParams: SP }) {
  const sp = await searchParams;
  const left = typeof sp.left === "string" ? sp.left : "";
  const right = typeof sp.right === "string" ? sp.right : "";
  if (!left || !right) {
    return (
      <div className="stack">
        <h1>Compare recoveries</h1>
        <div className="callout callout-unknown">Choose two runs on the <Link href="/replays">Replays</Link> page.</div>
      </div>
    );
  }
  const r = await compareRuns(left, right);
  return (
    <div className="stack">
      <nav aria-label="Breadcrumb" className="small"><Link href="/replays">← Replays</Link></nav>
      <h1>Healthy recovery versus persistent customer failure</h1>
      <p className="small muted">Same kind of successful configuration repair on both sides. Only one recovered its customers.</p>
      {r.ok ? <CompareView data={r.data} /> : <ReadFailure result={r} what="run comparison" />}
    </div>
  );
}
