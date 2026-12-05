import Link from "next/link";
import { AutoRefresh } from "@/components/feedback/AutoRefresh";
import { Card } from "@/components/ui/Page";
import { Time } from "@/components/ui/Time";
import type { DjangoEvidence, DjangoHistoryEvent, DjangoIncidentDetail, DjangoMerchantDetail } from "@/lib/django/types";
import { Actions } from "./Actions";
import { StatusTag, StepBar } from "./StepBar";
import styles from "./django.module.css";

/** Phases in which the worker, not an operator, moves next: the page follows them. */
const WORKER_PHASES = new Set(["INVESTIGATING", "PLANNING", "PREPARING_PR", "AWAITING_CI", "AWAITING_APPLY", "VERIFYING"]);

const TAB: Record<string, string> = { metric: "metrics", log: "logs", span: "traces", impact: "requests" };

/** Deep link for one evidence id: changes to Revisions, observations to their Observations tab. */
function evidenceHref(dataset: string, e: DjangoEvidence | undefined, id: string): string {
  const q = new URLSearchParams({ dataset });
  if (e?.kind === "change") {
    if (typeof e.object === "string") q.set("object", e.object);
    return `/revisions?${q}`;
  }
  q.set("tab", TAB[e?.kind ?? ""] ?? "requests");
  if (e && e.kind !== "impact") q.set("id", id);
  return `/observations?${q}`;
}

function EvidenceLinks({ incident, ids }: { incident: DjangoIncidentDetail; ids: string[] }) {
  if (!ids.length) return <span className="unknown">none cited</span>;
  const byId = new Map(incident.evidence.map((e) => [e.id, e]));
  return (
    <span className={styles.links}>
      {ids.map((id) => {
        const e = byId.get(id);
        return (
          <Link key={id} href={evidenceHref(incident.dataset_id, e, id)} className="tag tag-neutral evidence-link" title={e ? `${e.kind} evidence` : "Not in this incident's evidence set"} data-testid="dj-evidence-link">
            {id}
            {e ? null : " ?"}
          </Link>
        );
      })}
    </span>
  );
}

function Diff({ text }: { text: string }) {
  return (
    <pre className={styles.diff} data-testid="dj-diff">
      {text.split("\n").map((line, i) => {
        const cls = line.startsWith("+") && !line.startsWith("+++") ? styles.add : line.startsWith("-") && !line.startsWith("---") ? styles.del : styles.ctx;
        return (
          <span key={i} className={cls}>
            {line || " "}
          </span>
        );
      })}
    </pre>
  );
}

const EVENT_LABEL: Record<string, string> = {
  investigation_queued: "Investigation started",
  reasoning_succeeded: "Reasoning finished",
  reasoning_failed: "Reasoning failed",
  finding_reviewed: "Finding reviewed",
  controlled_pr_requested: "Released to Git",
  controlled_pr_opened: "Pull request opened",
  h2_merge_approved: "Merge approved",
  controlled_ci_checked: "CI checked",
  controlled_pr_merged: "Pull request merged",
  controlled_revision_observed: "Revision applied",
  controlled_recovery_measured: "Recovery minute measured",
  controlled_recovery_held: "Recovery held",
  verification_acknowledged: "Verification acknowledged",
  incident_closed: "Incident closed",
};

const label = (type: string) => EVENT_LABEL[type] ?? type.replaceAll("_", " ");

function History({ events }: { events: DjangoHistoryEvent[] }) {
  return (
    <ol className={styles.timeline} data-testid="dj-history">
      {[...events].reverse().map((e) => {
        const role = typeof e.payload.role === "string" ? e.payload.role : null;
        return (
          <li key={e.version} className={`${styles.event} ${role ? styles.eventHuman : ""}`} data-testid="dj-event">
            <span className={styles.eventHead}>
              <span className={styles.eventWhat}>{label(e.type)}</span>
              <span className="tag tag-neutral">{e.actor}</span>
              {role ? <span className="tag tag-green">{role}</span> : null}
            </span>
            <span className={styles.eventWhen}>
              <Time iso={e.occurred_at} withDate tz /> · #{e.version}
              {e.payload.lifecycle ? ` · ${e.payload.lifecycle.status ?? "no status"} / ${e.payload.lifecycle.phase}` : ""}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

export function MerchantIncidentView({ incident }: { incident: DjangoMerchantDetail }) {
  const measure = incident.merchant_impact[0];
  return (
    <Card title={`${incident.investigation_scope.merchant} payment investigation`} subtitle={`${incident.scope} · Read-only`}>
      <dl className={styles.kv}>
        <dt>State</dt><dd>{incident.state}</dd>
        <dt>Failed payments</dt><dd>{incident.impact.failed} of {incident.impact.eligible}</dd>
        <dt>Coverage</dt><dd>{Math.round(100 * incident.impact.coverage)}%</dd>
        <dt>Window</dt><dd><Time iso={incident.impact.window_start} withDate /> → <Time iso={incident.impact.window_end} tz /></dd>
        {measure ? <><dt>Success objective</dt><dd>{measure.policy.objective}</dd><dt>Policy result</dt><dd>{measure.policy_status}</dd></> : null}
      </dl>
      {incident.evidence.length ? (
        <table className="table">
          <thead><tr><th>Observed payment counter</th><th>Outcome</th><th>Last sample</th><th>Count</th></tr></thead>
          <tbody>{incident.evidence.map((row) => (
            <tr key={row.id}><td title={row.id}>{row.name}</td><td>{row.outcome}</td><td>{row.at ? <Time iso={row.at} tz /> : null}</td><td>{row.value}</td></tr>
          ))}</tbody>
        </table>
      ) : null}
    </Card>
  );
}

export function IncidentView({ incident, fetchedAt }: { incident: DjangoIncidentDetail; fetchedAt: string }) {
  const f = incident.finding;
  const p = incident.proposal;
  const r = incident.recovery;
  const v = r?.verification ?? null;
  return (
    <div className="stack" data-testid="dj-incident-detail">
      {WORKER_PHASES.has(incident.phase) ? <AutoRefresh everyMs={2000} /> : null}

      <div className="panel">
        <div className="panel-body stack" style={{ gap: 14 }}>
          <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
            <h1 style={{ margin: 0, fontSize: "var(--fs-xl)" }} data-testid="dj-title">{incident.dataset_id}</h1>
            <StatusTag status={incident.status} />
            {incident.priority ? <span className={`tag ${incident.priority === "P1" ? "tag-solid-red" : "tag-amber"}`}>{incident.priority}</span> : null}
            <span className="tag tag-neutral">{incident.scope}</span>
            <span className="spacer" />
            <span className="small muted">
              {incident.operator.actor} · {incident.operator.roles.join(", ") || "no role"} · read <Time iso={fetchedAt} tz />
            </span>
          </div>
          <StepBar status={incident.status} phase={incident.phase} />
          <Actions incident={incident} />
        </div>
      </div>

      <div className={styles.grid}>
        <Card title="Finding" subtitle={f ? `Revision ${incident.finding_revision} · ${f.status}` : undefined} testId="dj-finding">
          {f ? (
            <dl className={styles.kv}>
              <dt>Cause</dt>
              <dd>{f.summary || <span className="unknown">none</span>}</dd>
              <dt>Owner</dt>
              <dd>{f.owner || <span className="unknown">unassigned</span>}</dd>
              <dt>Evidence</dt>
              <dd><EvidenceLinks incident={incident} ids={f.evidence_ids} /></dd>
              <dt>Changes</dt>
              <dd><EvidenceLinks incident={incident} ids={f.change_ids} /></dd>
              {f.alternative ? (<><dt>Alternative</dt><dd>{f.alternative}</dd></>) : null}
              {f.missing_evidence ? (<><dt>Missing</dt><dd>{f.missing_evidence}</dd></>) : null}
              {incident.review ? (
                <>
                  <dt>Review</dt>
                  <dd data-testid="dj-review-result">
                    {incident.review.decision} by {incident.review.actor} ({incident.review.role}) at <Time iso={incident.review.reviewed_at} tz />
                    {incident.review.rationale ? `: ${incident.review.rationale}` : ""}
                  </dd>
                </>
              ) : null}
            </dl>
          ) : (
            <p className="small muted">The investigator is still working.</p>
          )}
        </Card>

        <Card title="Impact" subtitle="Measured by the backend" testId="dj-impact">
          <dl className={styles.kv}>
            <dt>Failed</dt>
            <dd className="num">{incident.impact.failed}</dd>
            <dt>Eligible</dt>
            <dd className="num">{incident.impact.eligible}</dd>
            <dt>Excluded</dt>
            <dd className="num">{incident.impact.excluded}</dd>
            <dt>Coverage</dt>
            <dd className="num">{incident.impact.coverage}</dd>
            <dt>Objective</dt>
            <dd className="num">{incident.impact.objective}</dd>
            <dt>Window</dt>
            <dd><Time iso={incident.impact.window_start} withDate /> → <Time iso={incident.impact.window_end} tz /></dd>
          </dl>
        </Card>
      </div>

      {p ? (
        <Card title="Proposal" subtitle={`Plan revision ${p.finding_revision}`} testId="dj-proposal">
          <div className="stack" style={{ gap: 12 }}>
            <dl className={styles.kv}>
              <dt>Change</dt>
              <dd>{p.summary}</dd>
              <dt>Target</dt>
              <dd>{p.target}</dd>
              <dt>Expect</dt>
              <dd>{p.expected_signal}</dd>
              <dt>Verify</dt>
              <dd>{p.verification}</dd>
              <dt>Rollback</dt>
              <dd>{p.rollback}</dd>
              <dt>Evidence</dt>
              <dd><EvidenceLinks incident={incident} ids={p.evidence_ids} /></dd>
            </dl>
            {p.patch?.length ? (
              <div className="table-wrap">
                <table className="table" data-testid="dj-patch">
                  <thead>
                    <tr><th>Object</th><th>Field</th><th>From</th><th>To</th><th>File @ base</th></tr>
                  </thead>
                  <tbody>
                    {p.patch.map((x) => (
                      <tr key={`${x.change_id}-${x.field}`}>
                        <td>{x.object_kind}/{x.target}</td>
                        <td className={styles.mono}>{x.field}</td>
                        <td className={`${styles.mono} ${styles.delText}`}>{x.from_value}</td>
                        <td className={`${styles.mono} ${styles.addText}`}>{x.to_value}</td>
                        <td className={styles.mono}>{x.repository}/{x.path} @ {x.base_revision.slice(0, 7)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="small muted">No patch: this proposal is advice only.</p>
            )}
            {!incident.controlled_recovery_enabled ? <p className="small muted">Controlled recovery is not enabled for this dataset.</p> : null}
          </div>
        </Card>
      ) : null}

      {r ? (
        <Card title="Recovery" subtitle={r.hold_reason ? `Held: ${r.hold_reason}` : r.status} testId="dj-recovery">
          <div className="stack" style={{ gap: 14 }}>
            <dl className={styles.kv}>
              <dt>Released</dt>
              <dd>{r.release ? <>{r.release.actor} at <Time iso={r.release.occurred_at} tz /></> : <span className="unknown">pending</span>}</dd>
              <dt>Pull request</dt>
              <dd data-testid="dj-pr">{r.pr ? <>{r.pr.pr_id} · {r.pr.repository} · head <span className={styles.mono}>{r.pr.head_sha.slice(0, 10)}</span></> : <span className="unknown">being prepared</span>}</dd>
              <dt>Merge approval</dt>
              <dd>{r.grant ? <>{r.grant.actor} · {r.grant.status} · expires <Time iso={r.grant.expires_at} tz /></> : <span className="unknown">not yet</span>}</dd>
              <dt>CI</dt>
              <dd data-testid="dj-ci">
                {r.ci ? (
                  <span className={styles.links}>
                    <span className={`tag ${r.ci.status === "passed" ? "tag-green" : "tag-amber"}`}>{r.ci.status}</span>
                    {Object.entries(r.ci.checks ?? {}).map(([name, ok]) => (
                      <span key={name} className={`tag ${ok ? "tag-neutral" : "tag-red"}`}>{ok ? "✓" : "✗"} {name}</span>
                    ))}
                  </span>
                ) : <span className="unknown">not run</span>}
              </dd>
              <dt>Merge</dt>
              <dd data-testid="dj-merge">{r.merge ? <span className={styles.mono}>{r.merge.revision.slice(0, 10)}</span> : <span className="unknown">not merged</span>}</dd>
              <dt>Applied</dt>
              <dd>{r.applied ? <>observed <Time iso={r.applied.observed_at} tz />{r.applied.cause_removed ? " · cause removed" : " · cause still present"}</> : <span className="unknown">not observed</span>}</dd>
            </dl>
            {r.pr?.diff ? <Diff text={r.pr.diff} /> : null}
            {v ? (
              <div data-testid="dj-verification">
                <div className={styles.counter}>
                  <strong data-testid="dj-healthy">{v.consecutive_healthy}</strong>
                  <span>of {v.required} healthy minutes</span>
                  <span className={`tag ${v.status === "verified" ? "tag-green" : "tag-neutral"}`} data-testid="dj-verification-status">{v.status}</span>
                </div>
                <div className={styles.pips} aria-hidden="true">
                  {Array.from({ length: v.required }, (_, i) => (
                    <span key={i} className={`${styles.pip} ${i < v.consecutive_healthy ? styles.pipOn : ""}`} />
                  ))}
                </div>
              </div>
            ) : null}
            {r.acknowledgment ? <p className="small">Acknowledged by {r.acknowledgment.actor} at <Time iso={r.acknowledgment.occurred_at} tz />{r.acknowledgment.rationale ? `: ${r.acknowledgment.rationale}` : ""}</p> : null}
            {r.closure ? <p className="small" data-testid="dj-closure">Closed by {r.closure.actor} at <Time iso={r.closure.occurred_at} tz />{r.closure.rationale ? `: ${r.closure.rationale}` : ""}</p> : null}
          </div>
        </Card>
      ) : null}

      <Card title="History" subtitle={`${incident.history.length} events`} testId="dj-history-card">
        <History events={incident.history} />
      </Card>
    </div>
  );
}
