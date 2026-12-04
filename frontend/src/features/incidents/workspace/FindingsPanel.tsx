"use client";

import { useState } from "react";
import { DetailCard } from "@/components/ui/DetailCard";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import type { Candidate, ConfigDelta, EvidenceRef, Findings } from "@/lib/api/types";
import { ActionForm } from "./ActionForm";
import { useState as useLocalState } from "react";
import { useWorkspace } from "./context";
import styles from "./workspace.module.css";

function EvidenceChips({ refs, kind }: { refs: EvidenceRef[]; kind: "for" | "against" }) {
  const { openEvidence } = useWorkspace();
  if (refs.length === 0) return <span className="xs muted">{kind === "for" ? "No supporting evidence." : "No contradicting evidence found."}</span>;
  return (
    <ul className={styles.chips}>
      {refs.map((r) => (
        <li key={`${r.id}-${r.label}`}>
          <button type="button" className="evidence-link" onClick={() => openEvidence(r.id)} data-evidence={r.id}>
            <Icon name="link" size={11} /> {r.id}
          </button>{" "}
          <span className="small">{r.label}</span>
        </li>
      ))}
    </ul>
  );
}

const Unknown = () => <span className="unknown">unknown</span>;
const val = (v: string | null) => (v === null ? <Unknown /> : <code>{v}</code>);

export function ConfigDeltaView({ c }: { c: ConfigDelta }) {
  return (
    <div className={styles.config} data-testid="config-delta">
      <table className="table">
        <caption className={styles.tableCaption}>
          Field-level change on <strong>{c.object}</strong>
        </caption>
        <thead>
          <tr>
            <th scope="col">Field path</th>
            <th scope="col">Before</th>
            <th scope="col">After</th>
          </tr>
        </thead>
        <tbody>
          {c.fields.map((f) => (
            <tr key={f.path}>
              <th scope="row" className="mono xs">{f.path}</th>
              <td className={styles.before}>{val(f.before)}</td>
              <td className={styles.after}>{val(f.after)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <DetailCard title="Change record" icon="git" value={c.revision ?? "unknown"} hint={`${c.author ?? "author unknown"} · commit → onset`} testId="change-record">
      <dl className={styles.kvGrid}>
        <div><dt>Repository</dt><dd>{c.repository ?? <Unknown />}</dd></div>
        <div><dt>Revision</dt><dd>{c.revision ? <code>{c.revision}</code> : <Unknown />}</dd></div>
        <div><dt>Diff</dt><dd>{c.diff_id ? <code>{c.diff_id}</code> : <Unknown />}</dd></div>
        <div><dt>Change record</dt><dd>{c.change_id ? <code>{c.change_id}</code> : <Unknown />}</dd></div>
        <div><dt>Author</dt><dd>{c.author ?? <Unknown />}</dd></div>
        <div><dt>Merged by</dt><dd>{c.merger ?? <Unknown />}</dd></div>
        <div><dt>Applied by</dt><dd>{c.applier ?? <Unknown />}</dd></div>
        {c.emergency_record !== undefined ? <div><dt>Emergency record</dt><dd>{c.emergency_record ? <code>{c.emergency_record}</code> : "none"}</dd></div> : null}
      </dl>
      <ol className={styles.chrono} aria-label="Change chronology">
        <li><span>Commit</span> <Time iso={c.commit_at} /></li>
        <li><span>Merge</span> <Time iso={c.merge_at} /></li>
        <li><span>Sync</span> <Time iso={c.sync_at} /></li>
        <li><span>Onset</span> <Time iso={c.onset_at} /></li>
      </ol>
      </DetailCard>
    </div>
  );
}

function CandidateCard({ c, role }: { c: Candidate; role: "leading" | "alternative" | "other" }) {
  const label = role === "leading" ? "Leading cause" : role === "alternative" ? "Strongest alternative" : `Candidate ${c.rank}`;
  return (
    <article className={`${styles.candidate} ${role === "leading" ? styles.candidateLead : ""}`} data-testid={`candidate-${c.id}`} aria-label={`${label}: ${c.mechanism}`}>
      <header className="row">
        <span className="eyebrow">{label}</span>
        <span className="tag tag-neutral">{c.kind}</span>
        <span className="xs muted mono">{c.id}</span>
      </header>
      <p className={styles.mechanism}>{c.mechanism}</p>
      <p className="small muted">Object: {c.object}</p>
      {c.config ? <ConfigDeltaView c={c.config} /> : null}
      <div className={styles.forAgainst}>
        <div>
          <h4 className={styles.h4}><Icon name="check" size={12} /> Evidence for</h4>
          <EvidenceChips refs={c.evidence_for} kind="for" />
        </div>
        <div>
          <h4 className={styles.h4}><Icon name="x" size={12} /> Evidence against</h4>
          <EvidenceChips refs={c.evidence_against} kind="against" />
        </div>
      </div>
    </article>
  );
}

export function FindingsPanel({ findings }: { findings: Findings }) {
  const { incident } = useWorkspace();
  const p = findings.proposal;
  const leading = findings.candidates.find((c) => c.id === p.leading_id) ?? null;
  const alternative = findings.candidates.find((c) => c.id === p.alternative_id) ?? null;
  const others = findings.candidates.filter((c) => c !== leading && c !== alternative);
  const op = findings.operator;
  const opCand = op ? findings.candidates.find((c) => c.id === op.candidate_id) : null;
  const [correctTo, setCorrectTo] = useState<string>(findings.candidates.find((c) => c.id !== p.leading_id)?.id ?? findings.candidates[0]?.id ?? "");

  return (
    <section className="panel" aria-labelledby="findings-h" data-testid="findings-panel">
      <div className="panel-head">
        <h2 id="findings-h">Diagnosis and evidence</h2>
        <span className="small muted">
          {p.source === "model" ? `Machine proposal · ${p.model ?? "model"}` : p.source === "rules" ? "Rules baseline proposal" : "No proposal"} · <Time iso={p.produced_at} tz />
        </span>
      </div>
      <div className="panel-body stack">
        {findings.untrusted_flags.length ? (
          <div className="callout callout-amber small" role="note" data-testid="untrusted-flags">
            <strong><Icon name="shield" size={12} /> {findings.untrusted_flags.length} untrusted record{findings.untrusted_flags.length > 1 ? "s" : ""} flagged.</strong> Treated as data only; it changed nothing.
            <ul className={styles.chips}>
              {findings.untrusted_flags.map((f) => (
                <li key={f.evidence_id}>
                  <UntrustedLink id={f.evidence_id} /> {f.reason}
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {p.degraded ? (
          <div className="callout callout-amber small" role="note" data-testid="degraded">
            <strong>Degraded reasoning.</strong> {p.degraded}
          </div>
        ) : null}

        <div className={styles.decisionBanner} data-testid="operator-finding">
          {op ? (
            <>
              <span className={`tag ${op.kind === "confirmed" ? "tag-green" : "tag-amber"}`}>
                <Icon name="user" size={11} /> Operator {op.kind}
              </span>
              <span>
                <strong>{op.actor.name}</strong> {op.kind} <span className="mono">{op.candidate_id}</span>
                {opCand ? ` (${opCand.mechanism})` : ""} at <Time iso={op.at} tz />: “{op.rationale}”
              </span>
            </>
          ) : (
            <>
              <span className="tag tag-amber"><Icon name="bot" size={11} /> Machine proposal only</span>
              <span>No human has confirmed or corrected this attribution.</span>
            </>
          )}
        </div>

        {p.abstention ? (
          <div className="callout callout-unknown" data-testid="abstention">
            <strong><Icon name="question" size={13} /> Abstained: no supported mechanism.</strong>
            <p className="small" style={{ marginTop: 4 }}>{p.abstention.gap}</p>
            <p style={{ marginTop: 8 }}>
              <span className="eyebrow">Review question</span>
              <br />
              <strong data-testid="review-question">{p.abstention.question}</strong>
            </p>
          </div>
        ) : null}

        {leading ? <CandidateCard c={leading} role="leading" /> : null}
        {leading ? null : others.map((c) => <CandidateCard key={c.id} c={c} role="other" />)}

        <div className="detail-cards">
          {alternative ? (
            <DetailCard title="Strongest alternative" icon="layers" value={alternative.kind} hint={alternative.mechanism} testId="alternative">
              <CandidateCard c={alternative} role="alternative" />
              {p.discriminator ? (
                <div className="callout small" data-testid="discriminator">
                  <span className="eyebrow">What tells them apart</span>
                  <p>{p.discriminator}</p>
                </div>
              ) : null}
            </DetailCard>
          ) : null}
          {leading && others.length ? (
            <DetailCard title="Other candidates" icon="list" value={String(others.length)} hint="ruled less likely" testId="other-candidates">
              {others.map((c) => <CandidateCard key={c.id} c={c} role="other" />)}
            </DetailCard>
          ) : null}
          <DetailCard title="Sources searched" icon="search" value={String(findings.sources_searched.length)} hint="where the agent looked" testId="sources">
          <table className="table" data-testid="sources-searched">
            <tbody>
              {findings.sources_searched.map((s) => (
                <tr key={s.source}>
                  <th scope="row">{s.source}</th>
                  <td>{s.result}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </DetailCard>
        </div>

        <div className={styles.actions}>
          <ActionForm
            command="confirm-attribution"
            label="Confirm attribution"
            tone="primary"
            testId="confirm-attribution"
            body={() => ({ candidate_id: p.leading_id, expected_version: incident.version })}
          >
            <p className="small">You are confirming <span className="mono">{p.leading_id}</span>: {leading?.mechanism}</p>
          </ActionForm>
          <ActionForm
            command="correct-attribution"
            label="Correct attribution"
            testId="correct-attribution"
            body={() => (correctTo ? { candidate_id: correctTo, expected_version: incident.version } : null)}
          >
            <div className="field">
              <label htmlFor="correct-to">Correct finding</label>
              <select id="correct-to" className="select" value={correctTo} onChange={(e) => setCorrectTo(e.target.value)}>
                {findings.candidates.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.id} — {c.mechanism}
                  </option>
                ))}
              </select>
            </div>
          </ActionForm>
          {incident.attribution === "PROPOSED" || incident.attribution === "UNATTRIBUTED" ? <DeclineForm /> : null}
        </div>
      </div>
    </section>
  );
}

function UntrustedLink({ id }: { id: string }) {
  const { openEvidence } = useWorkspace();
  return (
    <button type="button" className="evidence-link" onClick={() => openEvidence(id)}>
      {id}
    </button>
  );
}

/** Decline to attribute: name the missing evidence and route the incident to human review (R2). */
function DeclineForm() {
  const [missing, setMissing] = useLocalState("");
  return (
    <ActionForm
      command="decline-attribution"
      label="Decline and request review"
      testId="decline-attribution"
      disabled={missing.trim().length < 3}
      disabledReason="Name the evidence that is missing."
      body={() => (missing.trim().length < 3 ? null : { missing_evidence: missing.trim() })}
    >
      <div className="field">
        <label htmlFor="decline-missing">Missing evidence</label>
        <input id="decline-missing" className="input" value={missing} onChange={(e) => setMissing(e.target.value)} placeholder="e.g. no destination span; pending_overflow not exported" />
      </div>
    </ActionForm>
  );
}
