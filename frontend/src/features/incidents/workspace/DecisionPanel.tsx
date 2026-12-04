"use client";

import { useState } from "react";
import { GuardOutcome, AutonomyTag } from "@/components/ui/StatusTags";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { shortDigest, shortSha } from "@/lib/format";
import type { Autonomy, GuardName, IncidentDetail, Plan } from "@/lib/api/types";
import { ActionForm, DisabledReason } from "./ActionForm";
import { useWorkspace } from "./context";
import styles from "./workspace.module.css";

const GUARD_LABEL: Record<GuardName, string> = {
  "human-recency": "Human recency",
  emergency: "Emergency",
  "self-heal-ownership": "Self-heal ownership",
  "sync-window": "Sync window",
  idempotency: "Idempotency",
  "blast-radius": "Blast radius",
  autonomy: "Autonomy",
  approval: "Approval",
};

const LADDER = ["retry", "refresh", "circuit-break", "shed-load", "fall-back", "roll-back", "quarantine", "escalate"] as const;
const LADDER_LABEL: Record<(typeof LADDER)[number], string> = {
  retry: "Retry with backoff",
  refresh: "Refresh",
  "circuit-break": "Circuit-break",
  "shed-load": "Shed load",
  "fall-back": "Fall back",
  "roll-back": "Roll back",
  quarantine: "Quarantine",
  escalate: "Escalate",
};

const STATUS: Record<Plan["status"], { cls: string; text: string }> = {
  proposed: { cls: "tag-amber", text: "Proposed — waiting on attribution" },
  held: { cls: "tag-amber", text: "Held" },
  "awaiting-approval": { cls: "tag-amber", text: "Awaiting approval" },
  approved: { cls: "tag-green", text: "Approved" },
  dispatched: { cls: "tag-neutral", text: "Dispatched" },
  completed: { cls: "tag-green", text: "Effect completed" },
  rejected: { cls: "tag-red", text: "Rejected" },
  refused: { cls: "tag-red", text: "Refused by guard" },
};

function yesNo(b: boolean) {
  return b ? <span className="tag tag-green">yes</span> : <span className="tag tag-red">no</span>;
}

function GuardChain({ plan }: { plan: Plan }) {
  const first = plan.guards.findIndex((g) => g.outcome === "hold" || g.outcome === "refuse" || g.outcome === "pending");
  const blocking = first >= 0 ? plan.guards[first] : null;
  return (
    <details className={styles.guards} open={!!blocking} data-testid="guard-chain">
      <summary>
        <strong>Guard chain</strong>{" "}
        {blocking ? (
          <span>
            — {blocking.outcome === "refuse" ? "refused" : blocking.outcome === "pending" ? "waiting" : "held"} at guard {first + 1}: <strong>{GUARD_LABEL[blocking.name]}</strong>
          </span>
        ) : (
          <span>— all eight guards pass</span>
        )}
      </summary>
      <ol className={styles.guardList}>
        {plan.guards.map((g, i) => (
          <li key={g.name} className={g.outcome === "hold" || g.outcome === "refuse" ? styles.guardBlocking : undefined} data-guard={g.name} data-outcome={g.outcome}>
            <span className={styles.guardNum}>{i + 1}</span>
            <div>
              <div className="row">
                <strong>{GUARD_LABEL[g.name]}</strong>
                <GuardOutcome outcome={g.outcome} />
              </div>
              <p className="small">{g.reason}</p>
              {g.unblock_by && g.outcome !== "pass" ? <p className="xs muted">Unblocked by: {g.unblock_by}</p> : null}
            </div>
          </li>
        ))}
      </ol>
    </details>
  );
}

function GitProgress({ plan }: { plan: Plan }) {
  const g = plan.git;
  if (!g) return <p className="small muted">No Git path: this action is not a repository change.</p>;
  return (
    <div className="stack" data-testid="git-progress">
      <p className="xs muted">
        {g.repository} · {g.adapter_label}
        {g.pr ? ` · ${g.pr.id} (${g.pr.state})` : ""}
      </p>
      <ol className={styles.steps}>
        {g.steps.map((s) => (
          <li key={s.key} data-step={s.key} data-state={s.state} className={styles[`step_${s.state.replace("-", "_")}`]}>
            <span className={styles.stepIcon} aria-hidden="true">
              {s.state === "done" ? <Icon name="check" size={12} /> : s.state === "pending" ? <Icon name="clock" size={12} /> : s.state === "failed" ? <Icon name="x" size={12} /> : <Icon name="dot" size={10} />}
            </span>
            <div>
              <strong>{s.label}</strong> <span className="visually-hidden">— {s.state}</span>
              <span className="xs muted"> {s.state === "done" ? <Time iso={s.at} /> : s.state === "pending" ? "pending" : s.state === "not-started" ? "not started" : s.state}</span>
              {s.detail ? <div className="xs">{s.detail}</div> : null}
            </div>
          </li>
        ))}
      </ol>
      <table className="table" data-testid="revisions">
        <caption className={styles.tableCaption}>Revisions (verification starts only when applied matches merged)</caption>
        <tbody>
          <tr><th scope="row">Merged</th><td className="mono">{shortSha(g.merged_sha)}</td></tr>
          <tr><th scope="row">Attempted by controller</th><td className="mono">{shortSha(g.attempted_sha)}</td></tr>
          <tr>
            <th scope="row">Successfully applied</th>
            <td className="mono">
              {shortSha(g.applied_sha)}{" "}
              {g.applied_sha && g.merged_sha && g.applied_sha !== g.merged_sha ? <span className="tag tag-amber">does not match merged — hold not started</span> : null}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}

function PlanCard({ plan, heading, primary }: { plan: Plan; heading: string; primary: boolean }) {
  const { incident } = useWorkspace();
  const st = STATUS[plan.status];
  const mergePending = plan.git?.steps.find((s) => s.key === "pr-approved")?.state === "pending";
  const reviewable = ["proposed", "awaiting-approval", "held"].includes(plan.status);
  return (
    <article className={`${styles.plan} ${primary ? "" : styles.planSecondary}`} aria-label={`${heading}: ${plan.action}`} data-testid={`plan-${plan.id}`}>
      <header className="stack" style={{ gap: 4 }}>
        <div className="row">
          <span className="eyebrow">{heading}</span>
          <span className={`tag ${st.cls}`} data-testid="plan-status">{st.text}</span>
        </div>
        <h3 className={styles.planTitle}>{plan.action}</h3>
        <p className="xs muted">
          Revision <strong data-testid="plan-revision">{plan.revision}</strong> · digest <code data-testid="plan-digest">{shortDigest(plan.digest)}</code> · {plan.id}
        </p>
      </header>

      {plan.held_reason ? (
        <div className="callout callout-amber small" role="note">
          <Icon name="pause" size={12} /> {plan.held_reason}
        </div>
      ) : null}

      <dl className={styles.kv}>
        <div><dt>Target</dt><dd>{plan.target}</dd></div>
        <div><dt>Owner</dt><dd>{plan.owner}</dd></div>
        <div><dt>Expected customer signal</dt><dd>{plan.expected_signal}</dd></div>
        <div><dt>Recovery hold</dt><dd>{plan.hold_minutes} consecutive covered healthy minutes</dd></div>
      </dl>

      <div>
        <h4 className={styles.h4}>Recovery ladder (least invasive first)</h4>
        <ol className={styles.ladder} aria-label="Recovery ladder">
          {LADDER.map((s) => (
            <li key={s} aria-current={s === plan.ladder_step ? "step" : undefined} className={s === plan.ladder_step ? styles.ladderOn : undefined}>
              {LADDER_LABEL[s]}
            </li>
          ))}
        </ol>
      </div>

      {plan.diff.length ? (
        <table className="table" data-testid="plan-diff">
          <caption className={styles.tableCaption}>Exact field-level diff</caption>
          <thead>
            <tr><th scope="col">Field</th><th scope="col">Before</th><th scope="col">After</th></tr>
          </thead>
          <tbody>
            {plan.diff.map((d) => (
              <tr key={d.path}>
                <th scope="row" className="mono xs">{d.path}</th>
                <td className={styles.before}>{d.before === null ? <span className="unknown">absent</span> : <code>{d.before}</code>}</td>
                <td className={styles.after}>{d.after === null ? <span className="unknown">absent</span> : <code>{d.after}</code>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}

      <table className="table" data-testid="plan-args">
        <caption className={styles.tableCaption}>Action arguments</caption>
        <tbody>
          {Object.entries(plan.arguments).map(([k, v]) => (
            <tr key={k}><th scope="row" className="mono xs">{k}</th><td className="mono xs">{String(v)}</td></tr>
          ))}
        </tbody>
      </table>

      <dl className={styles.kvGrid}>
        <div><dt>Idempotent</dt><dd>{yesNo(plan.effect.idempotent)}</dd></div>
        <div><dt>Reversible</dt><dd>{yesNo(plan.effect.reversible)}</dd></div>
        <div><dt>Allowlisted</dt><dd>{yesNo(plan.effect.allowlisted)}</dd></div>
        <div><dt>Blast radius</dt><dd>{plan.effect.blast_radius}</dd></div>
      </dl>

      <GuardChain plan={plan} />

      <div className={styles.approval} data-testid="approval">
        <span className="eyebrow">Approval</span>
        {plan.approval.state === "granted" ? (
          <p className="small">
            <span className="tag tag-green">Granted</span> by <strong>{plan.approval.by?.name}</strong> at <Time iso={plan.approval.at} /> for revision {plan.approval.bound_revision}, digest <code>{shortDigest(plan.approval.bound_digest)}</code>; expires <Time iso={plan.approval.expires_at} />.
          </p>
        ) : plan.approval.state === "expired" ? (
          <p className="small"><span className="tag tag-amber">Expired</span> {plan.approval.by ? `Granted by ${plan.approval.by.name}, ` : ""}expired at <Time iso={plan.approval.expires_at} />. {plan.approval.note}</p>
        ) : plan.approval.state === "invalidated" ? (
          <p className="small"><span className="tag tag-amber">Invalidated</span> {plan.approval.note}</p>
        ) : plan.approval.state === "rejected" ? (
          <p className="small"><span className="tag tag-red">Rejected</span> by {plan.approval.by?.name} at <Time iso={plan.approval.at} />.</p>
        ) : (
          <p className="small"><span className="tag tag-unknown">None</span> No approval recorded for revision {plan.revision}.</p>
        )}
        {plan.effect_id ? <p className="xs">External effect ID <code data-testid="effect-id">{plan.effect_id}</code></p> : null}
      </div>

      <GitProgress plan={plan} />

      {reviewable ? (
        <div className={styles.actions}>
          <ActionForm
            command="approve-revision"
            label="Approve this revision"
            tone="primary"
            testId="approve-revision"
            submitLabel={`Approve revision ${plan.revision}`}
            body={() => ({ plan_revision: plan.revision, digest: plan.digest })}
          >
            <div className="callout small">
              You approve exactly: <strong>{plan.action}</strong> on <strong>{plan.target}</strong>, revision <strong>{plan.revision}</strong>, digest <code>{shortDigest(plan.digest)}</code>. An edit or expiry invalidates this approval. Opening the PR and approving its merge diff are separate steps.
            </div>
          </ActionForm>
          <EditPlanForm plan={plan} />
          <ActionForm command="reject-plan" label="Reject with reason" tone="danger" testId="reject-plan" body={() => ({ plan_revision: plan.revision })} />
        </div>
      ) : null}

      {plan.status === "approved" ? (
        <div className={styles.actions}>
          <ActionForm
            command="execute"
            label="Execute approved action"
            tone="primary"
            testId="execute-action"
            submitLabel={`Execute revision ${plan.revision}`}
            body={() => ({ plan_id: plan.id, action: plan.ladder_step.replace("-", "_"), target: plan.target, plan_revision: plan.revision, digest: plan.digest })}
          >
            <div className="callout small">
              Releases <strong>{plan.id}</strong> revision {plan.revision} to the worker. The idempotency key is kept for this intent, so a retry or double submit applies the side effect once and records the replay.
            </div>
          </ActionForm>
        </div>
      ) : null}

      {mergePending ? (
        <div className={styles.actions}>
          <ActionForm
            command="approve-merge"
            label="Approve exact diff for merge"
            tone="primary"
            testId="approve-merge"
            body={() => ({ digest: plan.digest, expected_version: incident.version })}
          >
            <div className="callout small">
              CI passed on the PR head. You approve merging the exact diff above (digest <code>{shortDigest(plan.digest)}</code>). This is a separate authority from opening the PR.
            </div>
          </ActionForm>
        </div>
      ) : null}
    </article>
  );
}

function EditPlanForm({ plan }: { plan: Plan }) {
  const [base, setBase] = useState({ revision: plan.revision, args: plan.arguments });
  const [draft, setDraft] = useState<Record<string, string>>(() => Object.fromEntries(Object.entries(plan.arguments).map(([k, v]) => [k, String(v)])));
  const stale = base.revision !== plan.revision;
  const changedUpstream = Object.keys(plan.arguments).filter((k) => String(plan.arguments[k]) !== String(base.args[k]));

  const coerce = (k: string, v: string): string | number | boolean => {
    const orig = plan.arguments[k];
    if (typeof orig === "number") return Number(v);
    if (typeof orig === "boolean") return v === "true";
    return v;
  };
  const changed = Object.keys(draft).filter((k) => String(base.args[k]) !== draft[k]);

  return (
    <ActionForm
      command="edit-plan"
      label="Edit plan"
      testId="edit-plan"
      submitLabel="Create new revision"
      disabled={stale || changed.length === 0}
      disabledReason={stale ? "The plan changed since you started editing. Review and rebase first." : changed.length === 0 ? "Change at least one argument." : undefined}
      body={() => (stale || changed.length === 0 ? null : { plan_revision: base.revision, arguments: Object.fromEntries(changed.map((k) => [k, coerce(k, draft[k] ?? "")])) })}
    >
      {stale ? (
        <div className="callout callout-amber small" role="alert" data-testid="draft-stale">
          <strong>Your draft is based on revision {base.revision}; the plan is now revision {plan.revision}.</strong>
          {changedUpstream.length ? (
            <ul>
              {changedUpstream.map((k) => (
                <li key={k}>
                  <code>{k}</code>: {String(base.args[k])} → <strong>{String(plan.arguments[k])}</strong> (your draft: {draft[k]})
                </li>
              ))}
            </ul>
          ) : (
            <p>No argument changed upstream; the revision moved.</p>
          )}
          <button type="button" className="btn btn-sm" onClick={() => setBase({ revision: plan.revision, args: plan.arguments })}>
            I reviewed revision {plan.revision} — rebase my draft
          </button>
        </div>
      ) : null}
      <p className="xs muted">Editing creates a new revision and digest. Any existing approval is invalidated.</p>
      {Object.entries(plan.arguments).map(([k, v]) => (
        <div className="field" key={k}>
          <label htmlFor={`arg-${plan.id}-${k}`} className="mono">{k}</label>
          {typeof v === "boolean" ? (
            <select id={`arg-${plan.id}-${k}`} className="select" value={draft[k]} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })}>
              <option value="true">true</option>
              <option value="false">false</option>
            </select>
          ) : (
            <input id={`arg-${plan.id}-${k}`} className="input mono" type={typeof v === "number" ? "number" : "text"} value={draft[k] ?? ""} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} />
          )}
        </div>
      ))}
    </ActionForm>
  );
}

function AutonomyControl({ incident }: { incident: IncidentDetail }) {
  const levels: Autonomy[] = ["L0", "L1", "L2", "L3"];
  const [level, setLevel] = useState<Autonomy>(incident.autonomy);
  return (
    <ActionForm
      command="set-autonomy"
      label="Change autonomy"
      testId="set-autonomy"
      submitLabel={`Set autonomy to ${level}`}
      body={() => (level === incident.autonomy ? null : { level, expected_version: incident.version })}
    >
      <div className="field">
        <label htmlFor="autonomy-level">Level (ceiling {incident.autonomy_ceiling}; raising requires a platform engineer)</label>
        <select id="autonomy-level" className="select" value={level} onChange={(e) => setLevel(e.target.value as Autonomy)}>
          {levels.map((l) => (
            <option key={l} value={l}>
              {l}
              {l === "L0" ? " · observe" : l === "L1" ? " · propose" : l === "L2" ? " · approve exact action" : " · guarded autonomous"}
            </option>
          ))}
        </select>
      </div>
    </ActionForm>
  );
}

export function DecisionPanel({ incident }: { incident: IncidentDetail }) {
  const { readOnly } = useWorkspace();
  return (
    <section className={`panel ${styles.decision}`} aria-labelledby="decision-h" data-testid="decision-panel">
      <div className="panel-head">
        <h2 id="decision-h">Decision</h2>
        <AutonomyTag level={incident.autonomy} />
      </div>
      <div className="panel-body stack">
        <div className={styles.nextDecision} data-testid="next-decision">
          <span className="eyebrow">Next decision</span>
          <p>
            {incident.held ? <span className="tag tag-amber"><Icon name="pause" size={11} />Held</span> : null} <strong>{incident.next_decision}</strong>
          </p>
          {incident.kill_switch ? <p className="small" style={{ color: "var(--red-ink)" }}><Icon name="stop" size={12} /> Global stop active: no new writes.</p> : null}
        </div>

        {incident.lifecycle === "ESCALATED" && !readOnly ? (
          <div className="callout callout-red small" data-testid="escalated">
            <strong>Escalated.</strong> The agent stopped. A named human must resume planning before any new write.
            <ActionForm command="resume-planning" label="Resume planning" tone="primary" testId="resume-planning" body={() => ({ expected_version: incident.version })} />
          </div>
        ) : null}

        {incident.plan ? <PlanCard plan={incident.plan} heading={incident.next_plan ? "Previous step" : "Plan"} primary={!incident.next_plan} /> : <p className="small muted">No plan proposed.</p>}
        {incident.next_plan ? <PlanCard plan={incident.next_plan} heading="Next plan" primary /> : null}

        {!readOnly ? (
          <div className={styles.controls}>
            <h3 className={styles.h3}>Incident controls</h3>
            <p className="xs muted">Owner: {incident.owner?.name ?? "unassigned"} · autonomy {incident.autonomy}</p>
            <ActionForm command="takeover" label="Take over" testId="takeover" body={() => ({ expected_version: incident.version })} />
            <AutonomyControl incident={incident} />
            <ActionForm command="stop-agent" label="Stop the agent for this incident" tone="danger" testId="stop-agent" body={() => ({ expected_version: incident.version })} />
            <SeverityControl incident={incident} />
            <ActionForm command="return-to-review" label="Move back to review" testId="return-to-review" body={() => ({ expected_version: incident.version })} />
            <ActionForm command="escalate" label="Escalate to a human commander" tone="danger" testId="escalate" body={() => ({ expected_version: incident.version })}>
              <p className="small">Stops agent planning and hands the evidence bundle to a named human incident commander.</p>
            </ActionForm>
          </div>
        ) : (
          <DisabledReason reason="Historical replay: read-only. No command can be issued from this view." />
        )}
      </div>
    </section>
  );
}

function SeverityControl({ incident }: { incident: IncidentDetail }) {
  const options = ["SEV-1", "SEV-2", "SEV-3", "UNATTRIBUTED"] as const;
  const [sev, setSev] = useState<string>(incident.severity ?? "UNATTRIBUTED");
  return (
    <ActionForm
      command="change-severity"
      label="Change severity"
      testId="change-severity"
      submitLabel={`Set ${sev}`}
      disabled={sev === (incident.severity ?? "UNATTRIBUTED")}
      disabledReason="Choose a different severity."
      body={() => ({ severity: sev, expected_version: incident.version })}
    >
      <div className="field">
        <label htmlFor="sev-level">Severity (from measured impact and burn rate, never from log volume)</label>
        <select id="sev-level" className="select" value={sev} onChange={(e) => setSev(e.target.value)}>
          {options.map((o) => (
            <option key={o} value={o}>{o}</option>
          ))}
        </select>
      </div>
    </ActionForm>
  );
}
