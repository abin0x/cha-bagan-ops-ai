"use client";

import { useId, useState, type KeyboardEvent } from "react";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { duration, int, shortDigest } from "@/lib/format";
import type { IncidentDetail, IncidentEvent, TrajectoryStep } from "@/lib/api/types";
import { useWorkspace } from "./context";
import styles from "./workspace.module.css";

const OUTCOME: Record<NonNullable<IncidentEvent["outcome"]>, { cls: string; text: string }> = {
  accepted: { cls: "tag-green", text: "accepted" },
  refused: { cls: "tag-red", text: "refused" },
  replayed: { cls: "tag-neutral", text: "replay" },
  held: { cls: "tag-amber", text: "held" },
  escalated: { cls: "tag-red", text: "escalated" },
  info: { cls: "tag-neutral", text: "record" },
};

function EvidenceButtons({ ids }: { ids?: string[] }) {
  const { openEvidence } = useWorkspace();
  if (!ids?.length) return null;
  return (
    <span className={styles.inlineChips}>
      {ids.map((id) => (
        <button key={id} type="button" className="evidence-link" onClick={() => openEvidence(id)}>
          {id}
        </button>
      ))}
    </span>
  );
}

export function EventTimeline({ events, upToSeq }: { events: IncidentEvent[]; upToSeq?: number }) {
  const shown = [...events].filter((e) => upToSeq === undefined || e.seq <= upToSeq).sort((a, b) => a.seq - b.seq);
  return (
    <ol className={styles.timeline} data-testid="event-timeline">
      {shown.map((e) => {
        const o = OUTCOME[e.outcome ?? "info"];
        return (
          <li key={e.id} data-type={e.type} data-outcome={e.outcome ?? "info"}>
            <div className={styles.tlMeta}>
              <span className="mono xs">#{e.seq}</span>
              <Time iso={e.at} />
            </div>
            <div className={styles.tlBody}>
              <div className="row">
                <Icon name={e.actor.kind === "human" ? "user" : e.actor.kind === "agent" ? "bot" : "dot"} size={12} />
                <strong>{e.actor.name}</strong>
                <span className="xs muted">{e.actor.kind === "human" ? e.actor.role : e.actor.kind}</span>
                <code className="xs">{e.type}</code>
                <span className={`tag ${o.cls}`}>{o.text}</span>
              </div>
              <p className="small">{e.rationale}</p>
              <p className="xs muted">
                {e.plan_revision !== undefined ? `plan revision ${e.plan_revision}` : ""}
                {e.guard ? ` · guard ${e.guard}` : ""}
                {e.effect_id ? ` · effect ${e.effect_id}` : ""}
              </p>
              <EvidenceButtons ids={e.evidence_ids} />
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export function Trajectory({ steps, upToStep }: { steps: TrajectoryStep[]; upToStep?: number }) {
  const shown = steps.filter((s) => upToStep === undefined || s.step <= upToStep);
  if (!shown.length) return <p className="small muted">No agent steps recorded.</p>;
  const tokens = shown.reduce((a, s) => a + (s.tokens ?? 0), 0);
  const ms = shown.reduce((a, s) => a + s.duration_ms, 0);
  return (
    <div className="stack" data-testid="trajectory">
      <p className="xs muted">
        {shown.length} step(s) · {int(tokens)} tokens · {duration(ms)} elapsed · {shown.filter((s) => s.rejected).length} rejected output(s)
      </p>
      <ol className={styles.trajectory}>
        {shown.map((s) => (
          <li key={s.step} className={s.rejected ? styles.trajRejected : undefined} data-rejected={s.rejected ? "true" : undefined}>
            <details>
              <summary>
                <span className="mono xs">step {s.step}</span> <span className="tag tag-neutral">{s.stage}</span> <code>{s.tool}</code>{" "}
                {s.rejected ? <span className="tag tag-red"><Icon name="x" size={11} />rejected</span> : null}
                {s.stop_reason ? <span className="tag tag-amber"><Icon name="stop" size={11} />stopped</span> : null}
                <span className="small"> {s.decision_summary}</span>
              </summary>
              <dl className={styles.kvGrid}>
                <div><dt>At</dt><dd><Time iso={s.at} /></dd></div>
                <div><dt>Input digest</dt><dd><code>{shortDigest(s.input_digest)}</code></dd></div>
                <div><dt>Arguments (redacted)</dt><dd><code>{s.arguments}</code></dd></div>
                <div><dt>Result</dt><dd>{s.result}</dd></div>
                <div><dt>Guard outcome</dt><dd>{s.guard_outcome ?? "—"}</dd></div>
                <div><dt>Duration / tokens</dt><dd className="num">{duration(s.duration_ms)} · {s.tokens === null ? "n/a" : int(s.tokens)}</dd></div>
                {s.stop_reason ? <div><dt>Stop reason</dt><dd>{s.stop_reason}</dd></div> : null}
              </dl>
              <EvidenceButtons ids={s.evidence_ids} />
            </details>
          </li>
        ))}
      </ol>
    </div>
  );
}

function LearningView({ incident }: { incident: IncidentDetail }) {
  const l = incident.learning;
  if (!l) return <p className="small muted">Post-incident review is produced when the incident closes.</p>;
  return (
    <div className="stack" data-testid="learning">
      <p>{l.review_summary}</p>
      {l.correction ? (
        <div className="callout small">
          <span className="eyebrow">Earlier operator correction ({l.correction.from_incident})</span>
          <p>
            “{l.correction.text}” — <strong>{l.correction.actor.name}</strong>, <Time iso={l.correction.at} withDate tz />
          </p>
        </div>
      ) : null}
      {l.changed_decision ? (
        <table className="table">
          <caption className={styles.tableCaption}>Decision changed by that correction</caption>
          <tbody>
            <tr><th scope="row">Before</th><td>{l.changed_decision.before}</td></tr>
            <tr><th scope="row">After</th><td>{l.changed_decision.after}</td></tr>
            <tr><th scope="row">Supported by fresh evidence</th><td><EvidenceButtons ids={l.changed_decision.supported_by} /></td></tr>
          </tbody>
        </table>
      ) : null}
      <table className="table" data-testid="evaluation">
        <caption className={styles.tableCaption}>Evaluation (team-generated development labels)</caption>
        <thead>
          <tr><th scope="col">Measure</th><th scope="col" className="r">Result</th><th scope="col">Coverage</th></tr>
        </thead>
        <tbody>
          {l.evaluation.map((m) => (
            <tr key={m.metric}>
              <th scope="row">{m.metric}</th>
              <td className="r num">{m.denominator === 0 ? <span className="unknown">no denominator</span> : `${m.numerator ?? "?"} / ${m.denominator}`}</td>
              <td className="small">{m.coverage}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const TABS = [
  { id: "history", label: "Decision history" },
  { id: "trajectory", label: "Agent trajectory" },
  { id: "learning", label: "Post-incident review" },
] as const;
type TabId = (typeof TABS)[number]["id"];

export function HistoryPanel({ incident, upToSeq, upToStep }: { incident: IncidentDetail; upToSeq?: number; upToStep?: number }) {
  const [tab, setTab] = useState<TabId>("history");
  const base = useId();
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    const i = TABS.findIndex((t) => t.id === tab);
    const next = TABS[(i + (e.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length]!;
    setTab(next.id);
    document.getElementById(`${base}-${next.id}`)?.focus();
  };
  return (
    <section className="panel" aria-labelledby={`${base}-h`} data-testid="history-panel">
      <div className="panel-head">
        <h2 id={`${base}-h`}>History and agent activity</h2>
        <div role="tablist" aria-label="History views" className={styles.tabs} onKeyDown={onKey}>
          {TABS.map((t) => (
            <button
              key={t.id}
              id={`${base}-${t.id}`}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              aria-controls={`${base}-${t.id}-panel`}
              tabIndex={tab === t.id ? 0 : -1}
              onClick={() => setTab(t.id)}
            >
              {t.label}
              {t.id === "history" ? ` (${incident.events.length})` : t.id === "trajectory" ? ` (${incident.trajectory.length})` : ""}
            </button>
          ))}
        </div>
      </div>
      <div className="panel-body" role="tabpanel" id={`${base}-${tab}-panel`} aria-labelledby={`${base}-${tab}`}>
        {tab === "history" ? <EventTimeline events={incident.events} upToSeq={upToSeq} /> : tab === "trajectory" ? <Trajectory steps={incident.trajectory} upToStep={upToStep} /> : <LearningView incident={incident} />}
      </div>
    </section>
  );
}

export function AlertLinks({ incident }: { incident: IncidentDetail }) {
  const { openEvidence } = useWorkspace();
  if (!incident.alerts.length) return null;
  return (
    <section className="panel" aria-labelledby="alerts-h" data-testid="alert-links">
      <div className="panel-head">
        <h2 id="alerts-h">Source alerts correlated into this incident</h2>
        <span className="small muted">{incident.alerts.length} alerts · every original link preserved</span>
      </div>
      <div className="panel-body table-wrap">
        <table className="table">
          <thead>
            <tr><th scope="col">Alert</th><th scope="col">Service</th><th scope="col">Fired</th><th scope="col">Source</th></tr>
          </thead>
          <tbody>
            {incident.alerts.map((a) => (
              <tr key={a.id}>
                <th scope="row" className="mono xs">{a.id} · {a.name}</th>
                <td>{a.service}</td>
                <td><Time iso={a.fired_at} /></td>
                <td>
                  <button type="button" className="evidence-link" onClick={() => openEvidence(a.evidence_id)}>{a.evidence_id}</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
