"use client";

import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { int, pctOf, timeDhaka } from "@/lib/format";
import type { IncidentDetail, Verification } from "@/lib/api/types";
import { ActionForm } from "./ActionForm";
import { useWorkspace } from "./context";
import styles from "./workspace.module.css";

function StateTag({ state }: { state: "yes" | "no" | "pending" | "healthy" | "unhealthy" | "in-progress" | "not-started" | "closed" | "eligible" | "not-eligible" }) {
  switch (state) {
    case "yes":
    case "healthy":
    case "closed":
      return <span className="tag tag-green"><Icon name="check" size={11} />{state === "yes" ? "Yes" : state === "healthy" ? "Healthy" : "Closed"}</span>;
    case "eligible":
      return <span className="tag tag-green"><Icon name="check" size={11} />Eligible</span>;
    case "no":
    case "unhealthy":
      return <span className="tag tag-red"><Icon name="x" size={11} />{state === "no" ? "No" : "Not recovered"}</span>;
    case "in-progress":
      return <span className="tag tag-amber"><Icon name="clock" size={11} />In progress</span>;
    case "not-eligible":
      return <span className="tag tag-amber"><Icon name="pause" size={11} />Not eligible</span>;
    default:
      return <span className="tag tag-unknown">Pending</span>;
  }
}

export function HoldStrip({ v, testId }: { v: Verification; testId?: string }) {
  const h = v.hold;
  return (
    <div data-testid={testId ?? "hold-strip"}>
      <ol className={styles.hold} aria-label={`Recovery hold samples: ${h.consecutive_healthy} of ${h.required_intervals} consecutive healthy covered intervals`}>
        {h.samples.map((s) => {
          const kind = !s.covered ? "gap" : s.healthy ? "ok" : "bad";
          return (
            <li key={s.t} className={styles[`hold_${kind}`]} data-sample={kind}>
              <span className={styles.holdMark} aria-hidden="true">{kind === "ok" ? "✓" : kind === "bad" ? "✕" : "—"}</span>
              <span className="num">{timeDhaka(s.t, false)}</span>
              <span className="xs num">{kind === "gap" ? "no sample" : pctOf(s.value)}</span>
              <span className="xs muted num">{s.sample_count === null ? "n unknown" : `n=${int(s.sample_count)}`}</span>
              <span className="visually-hidden">{kind === "ok" ? "healthy" : kind === "bad" ? "unhealthy" : "gap, hold broken"}</span>
            </li>
          );
        })}
        {Array.from({ length: v.symptom.state === "in-progress" ? Math.max(0, h.required_intervals - h.consecutive_healthy) : 0 }).map((_, i) => (
          <li key={`todo-${i}`} className={styles.hold_todo}>
            <span className={styles.holdMark} aria-hidden="true">·</span>
            <span className="xs muted">awaiting</span>
          </li>
        ))}
      </ol>
      <p className="xs muted">
        Rule: {h.required_intervals} consecutive covered {h.interval_minutes}-minute intervals below {pctOf(h.threshold)}. A missing interval breaks the hold.
        {h.gap_reason ? ` ${h.gap_reason}` : ""}
      </p>
    </div>
  );
}

export function VerificationPanel({ incident }: { incident: IncidentDetail }) {
  const { readOnly } = useWorkspace();
  const v = incident.verification;
  if (!v) return null;
  const closed = !!v.closure.closed_by;
  return (
    <section className="panel" aria-labelledby="verify-h" data-testid="verification-panel">
      <div className="panel-head">
        <h2 id="verify-h">Recovery verification</h2>
        <span className="small muted">Closure needs every row, including a recorded verification. A green CI check or merged PR is not enough.</span>
      </div>
      <div className="panel-body stack">
        <div className="table-wrap">
        <table className={`table ${styles.verifyTable}`}>
          <thead>
            <tr>
              <th scope="col">Check</th>
              <th scope="col">Status</th>
              <th scope="col">Observed vs target</th>
            </tr>
          </thead>
          <tbody>
            <tr data-testid="verify-cause">
              <th scope="row">Cause removed</th>
              <td><StateTag state={v.cause_removed.state} /></td>
              <td className="small">{v.cause_removed.detail}</td>
            </tr>
            <tr data-testid="verify-applied">
              <th scope="row">Intended revision applied</th>
              <td><StateTag state={v.applied.state} /></td>
              <td className="small">
                {v.applied.detail}
                {v.applied.revision ? <> · <code>{v.applied.revision}</code></> : null}
              </td>
            </tr>
            <tr data-testid="verify-symptom">
              <th scope="row">Payment journey healthy over the hold</th>
              <td><StateTag state={v.symptom.state} /></td>
              <td className="small">
                Observed <strong>{v.symptom.observed}</strong> · target {v.symptom.target} · {v.hold.consecutive_healthy} of {v.hold.required_intervals} intervals
                <div className="xs muted">{v.symptom.detail}</div>
              </td>
            </tr>
            <tr data-testid="verify-recorded">
              <th scope="row">Verification recorded</th>
              <td><StateTag state={v.recorded ? "yes" : "pending"} /></td>
              <td className="small">
                {v.recorded ? (
                  <>
                    Recorded by <strong>{v.recorded.by.name}</strong> at <Time iso={v.recorded.at} tz />.
                  </>
                ) : (
                  "POST /incidents/{id}/verification after the hold completes."
                )}
              </td>
            </tr>
            <tr data-testid="verify-closure">
              <th scope="row">Human closure</th>
              <td><StateTag state={closed ? "closed" : v.closure.eligible ? "eligible" : "not-eligible"} /></td>
              <td className="small">
                {closed ? (
                  <>
                    Closed by <strong>{v.closure.closed_by?.name}</strong> at <Time iso={v.closure.closed_at} tz />.
                  </>
                ) : (
                  v.closure.reason
                )}
                {v.closure.budget_record ? <div className="xs">Budget record: {v.closure.budget_record}</div> : null}
                {v.budget_consumed !== null ? <div className="xs muted">Budget consumed: {pctOf(v.budget_consumed)}</div> : null}
              </td>
            </tr>
          </tbody>
        </table>
        </div>

        {v.hold.samples.length || v.symptom.state !== "not-started" ? <HoldStrip v={v} /> : <p className="small muted">The hold starts when the intended revision is observed applied.</p>}

        {!readOnly ? (
          <div className={styles.actions}>
            {incident.lifecycle === "RESOLVED" ? (
              <ActionForm command="reopen" label="Reopen incident" testId="reopen" body={() => ({ expected_version: incident.version })} />
            ) : (
              <>
                {incident.lifecycle === "VERIFYING" && !v.recorded ? (
                <ActionForm command="record-verification" label="Record verified recovery" tone="primary" testId="record-verification" body={() => ({ expected_version: incident.version })}>
                  <p className="small">Records that the cause is removed, the intended revision is applied and the indicator held healthy. Closure refuses without it.</p>
                </ActionForm>
                ) : null}
                {incident.lifecycle === "VERIFYING" && !v.recorded ? (
                  <ActionForm command="return-to-planning" label="Not recovered: return to planning" testId="return-to-planning" body={() => ({ expected_version: incident.version })} />
                ) : null}
                <ActionForm command="close" label="Close verified incident" tone="primary" testId="close-incident" body={() => ({ expected_version: incident.version, budget_consumed: v.budget_consumed })}>
                  <p className="small">Closing records your name, the recorded verification and the error-budget charge.</p>
                </ActionForm>
              </>
            )}
          </div>
        ) : null}
      </div>
    </section>
  );
}
