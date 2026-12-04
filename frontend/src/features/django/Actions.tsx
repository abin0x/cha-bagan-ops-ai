"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { newKey, sendCommand, type DjangoOutcome } from "@/lib/django/client";
import type { DjangoIncidentDetail } from "@/lib/django/types";
import { Outcome } from "./Outcome";
import styles from "./django.module.css";

/**
 * One idempotency key per operator intent. A lost answer keeps the key, so pressing again replays the
 * same command and the backend answers "already applied" instead of applying it twice.
 */
function useCommand(incidentId: string) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<DjangoOutcome | null>(null);
  const pending = useRef<{ intent: string; key: string } | null>(null);

  const run = async (name: string, route: string, body: Record<string, unknown>) => {
    const intent = `${route}:${JSON.stringify(body)}`;
    if (pending.current?.intent !== intent) pending.current = { intent, key: newKey() };
    setBusy(name);
    const out = await sendCommand(`/incidents/${encodeURIComponent(incidentId)}/${route}`, body, pending.current.key);
    setBusy(null);
    setOutcome(out);
    if (out.kind !== "unavailable") pending.current = null;
    if (out.kind === "accepted") router.refresh();
    return out;
  };
  return { busy, outcome, run };
}

const FINDING_FIELDS = ["status", "summary", "owner", "evidence_ids", "change_ids", "alternative", "missing_evidence"] as const;

export function Actions({ incident }: { incident: DjangoIncidentDetail }) {
  const { busy, outcome, run: send } = useCommand(incident.id);
  const op = incident.operator;
  const r = incident.recovery;
  const verificationDigest = r?.verification?.digest ?? null;
  const ackDigest = r?.acknowledgment?.verification_digest ?? null;

  const [chosen, setDecision] = useState<"confirm" | "correct" | "decline" | null>(null);
  const [rationale, setRationale] = useState("");
  const [correction, setCorrection] = useState(() =>
    JSON.stringify(Object.fromEntries(FINDING_FIELDS.map((k) => [k, incident.finding?.[k] ?? (k.endsWith("_ids") ? [] : "")])), null, 2),
  );
  const [jsonError, setJsonError] = useState<string | null>(null);
  const run = async (name: string, route: string, body: Record<string, unknown>) => {
    const out = await send(name, route, body);
    if (out.kind === "accepted") setRationale("");
  };

  // Gates mirror the backend's own operator pages; capabilities come from GET /incidents/<id>.
  const canConfirm = incident.finding?.status === "finding" && !incident.review;
  // Until the operator picks, the default follows the finding as it is now (it may arrive after first render).
  const decision = chosen === "confirm" && !canConfirm ? "decline" : (chosen ?? (canConfirm ? "confirm" : "decline"));
  const showReview = op.can_review;
  const showRelease = incident.state === "PROPOSED" && !!incident.proposal_digest && incident.controlled_recovery_enabled && op.can_release && !r;
  const showApprove = incident.state === "AWAITING_H2" && !!r?.pr && op.can_approve_merge;
  const showAck = incident.state === "AWAITING_H3" && !!verificationDigest && ackDigest !== verificationDigest && op.can_close;
  const showClose = incident.state === "AWAITING_H3" && !!verificationDigest && ackDigest === verificationDigest && op.can_close;
  const any = showReview || showRelease || showApprove || showAck || showClose;

  const review = (e: React.FormEvent) => {
    e.preventDefault();
    setJsonError(null);
    const body: Record<string, unknown> = { decision, finding_revision: incident.finding_revision, evidence_digest: incident.evidence_digest, rationale };
    if (decision === "correct") {
      try {
        body.correction = JSON.parse(correction);
      } catch {
        setJsonError("The corrected finding is not valid JSON.");
        return;
      }
    }
    void run("review", "attribution", body);
  };

  return (
    <div className={styles.actions} data-testid="dj-actions">
      {!any ? (
        <p className="small muted" data-testid="dj-no-action">
          Nothing for {op.actor} ({op.roles.join(", ") || "no role"}) to do in phase {incident.phase}.
        </p>
      ) : null}

      {showReview ? (
        <form className={styles.actions} onSubmit={review} data-testid="dj-review">
          <div role="radiogroup" aria-label="Review decision" className={styles.actionRow}>
            {(["confirm", "correct", "decline"] as const).map((d) => (
              <label key={d} className="row" style={{ gap: 4 }}>
                <input type="radio" name="decision" value={d} checked={decision === d} disabled={d === "confirm" && !canConfirm} onChange={() => setDecision(d)} data-testid={`dj-decision-${d}`} />
                {d[0]!.toUpperCase() + d.slice(1)}
              </label>
            ))}
          </div>
          <div className="field">
            <label htmlFor="dj-rationale" className="small">Rationale{decision === "confirm" ? " (optional)" : ""}</label>
            <textarea id="dj-rationale" className="textarea" rows={2} value={rationale} onChange={(e) => setRationale(e.target.value)} data-testid="dj-rationale" />
          </div>
          {decision === "correct" ? (
            <div className="field">
              <label htmlFor="dj-correction" className="small">Corrected finding (JSON)</label>
              <textarea id="dj-correction" className="textarea" rows={9} style={{ fontFamily: "var(--font-mono)", fontSize: 12 }} value={correction} onChange={(e) => setCorrection(e.target.value)} />
              {jsonError ? <span className="small" role="alert" style={{ color: "var(--red-ink)" }}>{jsonError}</span> : null}
            </div>
          ) : null}
          <div className={styles.actionRow}>
            <button type="submit" className="btn btn-primary" disabled={busy !== null} data-testid="dj-review-submit">
              {busy === "review" ? "Sending…" : "Submit review"}
            </button>
            <span className="small muted">Finding revision {incident.finding_revision}</span>
          </div>
        </form>
      ) : null}

      {showRelease ? (
        <div className={styles.actionRow}>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy !== null}
            data-testid="dj-release"
            onClick={() =>
              // TODO(acknowledged_holds): send the holds the platform engineer acknowledged once the
              // backend's release command accepts that field (not in docs/api.md on main yet).
              run("release", "actions", { plan_revision: incident.proposal?.finding_revision, plan_digest: incident.proposal_digest })
            }
          >
            {busy === "release" ? "Releasing…" : "Release to Git"}
          </button>
          <span className="small muted">Opens a pull request with the patch below.</span>
        </div>
      ) : null}

      {showApprove && r?.pr ? (
        <form
          className={styles.actionRow}
          onSubmit={(e) => {
            e.preventDefault();
            const pr = r.pr!;
            void run("approve", "approvals", {
              decision: "approve",
              stage: "merge",
              pr_id: pr.pr_id,
              repository: pr.repository,
              target: pr.target,
              base_sha: pr.base_sha,
              head_sha: pr.head_sha,
              diff_digest: pr.diff_digest,
              plan_revision: pr.plan_revision,
              rationale,
            });
          }}
        >
          <input className="input" style={{ flex: "1 1 240px" }} placeholder="Why this diff is safe to merge" aria-label="Approval rationale" value={rationale} onChange={(e) => setRationale(e.target.value)} data-testid="dj-approve-rationale" />
          <button type="submit" className="btn btn-primary" disabled={busy !== null} data-testid="dj-approve">
            {busy === "approve" ? "Approving…" : `Approve merge of ${r.pr.pr_id}`}
          </button>
        </form>
      ) : null}

      {showAck || showClose ? (
        <form
          className={styles.actionRow}
          onSubmit={(e) => {
            e.preventDefault();
            void run(showAck ? "ack" : "close", showAck ? "verification" : "closure", { verification_digest: verificationDigest, rationale });
          }}
        >
          <input className="input" style={{ flex: "1 1 240px" }} placeholder={showAck ? "What you checked in the hold" : "Closing note"} aria-label="Rationale" value={rationale} onChange={(e) => setRationale(e.target.value)} data-testid="dj-resolve-rationale" />
          <button type="submit" className="btn btn-primary" disabled={busy !== null} data-testid={showAck ? "dj-acknowledge" : "dj-close"}>
            {busy ? "Sending…" : showAck ? "Acknowledge recovery" : "Close incident"}
          </button>
        </form>
      ) : null}

      {outcome ? <Outcome outcome={outcome} /> : null}
    </div>
  );
}
