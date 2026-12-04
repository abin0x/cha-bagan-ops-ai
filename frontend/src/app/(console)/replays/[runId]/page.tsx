import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { notFound } from "next/navigation";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { SourceBadge } from "@/components/ui/StatusTags";
import { Time } from "@/components/ui/Time";
import { IncidentWorkspace } from "@/features/incidents/workspace/IncidentWorkspace";
import { Scrubber } from "@/features/replays/Scrubber";
import { getReplay, getReplayEvidence } from "@/lib/api/server";

type Params = Promise<{ runId: string }>;
type SP = Promise<Record<string, string | string[] | undefined>>;

export async function generateMetadata({ params }: { params: Params }): Promise<Metadata> {
  const { runId } = await params;
  return { title: `Replay ${runId}` };
}

export default async function ReplayPage({ params, searchParams }: { params: Params; searchParams: SP }) {
  const { runId } = await params;
  const sp = await searchParams;
  const evidenceId = typeof sp.evidence === "string" ? sp.evidence : null;
  const [r, evidence] = await Promise.all([getReplay(runId), evidenceId ? getReplayEvidence(runId, evidenceId) : Promise.resolve(null)]);
  if (!r.ok) {
    if (r.kind === "missing") notFound();
    return <ReadFailure result={r} what={`replay ${runId}`} />;
  }
  const { run, snapshot, positions } = r.data;
  const max = positions.at(-1)?.seq ?? 0;
  const stepParam = Number(typeof sp.step === "string" ? sp.step : max);
  const step = Number.isFinite(stepParam) ? Math.max(1, Math.min(max, stepParam)) : max;
  const at = positions.find((p) => p.seq === step)?.at;
  const trajStep = snapshot && at ? snapshot.trajectory.filter((t) => Date.parse(t.at) <= Date.parse(at)).length : undefined;

  return (
    <div className="stack">
      <nav aria-label="Breadcrumb" className="small"><Link href="/replays">← Replays</Link></nav>
      <section className="panel" aria-label="Run identity" data-testid="run-identity">
        <div className="panel-head">
          <h1 style={{ fontSize: "var(--fs-lg)" }}>
            <span className="tag tag-neutral">{run.case_id}</span> {run.case_title}
          </h1>
          <SourceBadge profile={run.profile} />
          <span className="tag tag-neutral">Read-only replay</span>
        </div>
        <div className="panel-body small">
          Run <code>{run.run_id}</code> · seed {run.seed ?? "—"} · scenario clock {run.clock ? <Time iso={run.clock} withDate tz /> : "—"} · manifest{" "}
          <code>{run.input_identity.manifest ?? "none"}</code> · schema {run.input_identity.schema ?? "—"} · hash <code>{run.input_identity.hash ?? "—"}</code>
        </div>
      </section>
      {run.status === "blocked" || !snapshot ? (
        <div className="callout callout-amber" role="status" data-testid="run-blocked">
          <strong>Blocked: this run has no input.</strong>
          <p className="small">{run.blocker}</p>
        </div>
      ) : (
        <Suspense>
          <Scrubber positions={positions} current={step} />
          <IncidentWorkspace
            initial={snapshot}
            fetchedAt={snapshot.scenario_clock}
            initialEvidence={evidence}
            mode="replay"
            replayRunId={run.run_id}
            upToSeq={step}
            upToStep={trajStep}
          />
        </Suspense>
      )}
    </div>
  );
}
