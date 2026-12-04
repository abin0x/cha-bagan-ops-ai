"use client";

import { useId, useState, type ReactNode } from "react";
import { endpointOf, type CommandOutcome } from "@/lib/api/client";
import type { CommandName } from "@/lib/api/types";
import { Icon } from "@/components/ui/Icon";
import { capabilityOf, useWorkspace } from "./context";
import { useCommand } from "./useCommand";
import styles from "./workspace.module.css";

/** The four 409s the statement requires to be distinguishable (approval-missing, human-change-recent, invalid-transition, verification-missing), plus the other state refusals. */
const REFUSAL: Record<string, string> = {
  "approval-missing": "Approval not granted",
  "human-change-recent": "A human changed the target recently",
  "invalid-transition": "Invalid transition from the current state",
  "verification-missing": "No recorded verification",
  "recovery-not-observed": "Recovery not observed yet",
  "controller-conflict": "Another controller owns this object",
  "kill-switch": "Global stop active",
  "guard-refused": "Refused by a guard",
  "no-merge-pending": "Nothing awaiting merge",
  "no-plan": "No plan",
};

function RefusalContext({ ctx }: { ctx: Record<string, unknown> }) {
  const rows: [string, string][] = [];
  if (typeof ctx.approver_role === "string") rows.push(["Approver role", ctx.approver_role === "platform" ? "Platform engineer" : ctx.approver_role]);
  if (typeof ctx.human_change === "string") rows.push(["Human change", ctx.human_change]);
  if (typeof ctx.current_status === "string") rows.push(["Current status", ctx.current_status]);
  if (typeof ctx.prior_state === "string") rows.push(["State left in", ctx.prior_state]);
  if (typeof ctx.hold === "string") rows.push(["Recovery hold", ctx.hold]);
  if (!rows.length) return null;
  return (
    <dl className={styles.refusal}>
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function OutcomeMessage({ outcome }: { outcome: CommandOutcome | null }) {
  if (!outcome) return null;
  const map: Record<CommandOutcome["kind"], { cls: string; title: string }> = {
    accepted: { cls: "callout-green", title: "Recorded" },
    pending: { cls: "callout-amber", title: "Still processing" },
    denied: { cls: "callout-amber", title: "Permission denied" },
    missing: { cls: "callout-unknown", title: "Record not found" },
    stale: { cls: "callout-amber", title: "Changed since you reviewed it" },
    conflict: { cls: "callout-red", title: "Key conflict" },
    expired: { cls: "callout-amber", title: "Approval expired" },
    refused: { cls: "callout-amber", title: "Refused by the server" },
    invalid: { cls: "callout-red", title: "Not accepted" },
    outage: { cls: "callout-red", title: "API temporarily unavailable" },
    uncertain: { cls: "callout-amber", title: "Result unknown" },
  };
  const m = map[outcome.kind];
  const text =
    outcome.kind === "accepted"
      ? `${outcome.result.message}${outcome.result.replayed ? " (stored result replayed; no new effect)" : ""}${outcome.result.event_seq ? ` · event #${outcome.result.event_seq}` : ""}`
      : outcome.message;
  return (
    <div className={`callout ${m.cls} small`} role={outcome.kind === "accepted" ? "status" : "alert"} data-testid={`outcome-${outcome.kind}`} data-code={outcome.kind === "refused" ? outcome.code : undefined}>
      <strong>{outcome.kind === "refused" ? REFUSAL[outcome.code] ?? m.title : m.title}.</strong> {text}
      {outcome.kind === "refused" ? (
        <>
          <span className="mono xs" style={{ marginLeft: 6 }}>409 {outcome.code}</span>
          <RefusalContext ctx={outcome.context} />
          {outcome.detail ? <div className="xs">{outcome.detail}</div> : null}
        </>
      ) : null}
      {outcome.kind === "stale" ? <div>The view has been refreshed. Review the current revision before submitting again; your rationale is kept.</div> : null}
      {outcome.kind === "uncertain" || outcome.kind === "outage" ? <div>Submitting again reuses the same key, so it cannot apply twice.</div> : null}
    </div>
  );
}

export function DisabledReason({ reason }: { reason?: string }) {
  if (!reason) return null;
  return (
    <p className={styles.disabledReason}>
      <Icon name="shield" size={12} /> {reason}
    </p>
  );
}

/**
 * A deliberate operator command: a button that expands into a short form with
 * a required rationale. Disabled states always show the server's reason.
 */
export function ActionForm({
  command,
  label,
  submitLabel,
  tone = "default",
  body,
  children,
  testId,
  rationaleLabel = "Rationale (recorded with your name)",
  disabled,
  disabledReason,
  defaultOpen = false,
}: {
  command: CommandName;
  label: string;
  submitLabel?: string;
  tone?: "primary" | "danger" | "default";
  body: () => Record<string, unknown> | null;
  children?: ReactNode;
  testId: string;
  rationaleLabel?: string;
  disabled?: boolean;
  disabledReason?: string;
  defaultOpen?: boolean;
}) {
  const { incident, readOnly } = useWorkspace();
  const cap = capabilityOf(incident, command);
  const { submit, pending, outcome } = useCommand(command);
  const [open, setOpen] = useState(defaultOpen);
  const [rationale, setRationale] = useState("");
  const id = useId();
  if (readOnly) return null;

  const blocked = !cap.allowed || disabled;
  const reason = !cap.allowed ? cap.reason : disabledReason;
  const btnCls = tone === "primary" ? "btn btn-primary" : tone === "danger" ? "btn btn-danger" : "btn";

  return (
    <div className={styles.action} data-testid={testId}>
      {!open ? (
        <>
          <button type="button" className={btnCls} disabled={!cap.allowed} onClick={() => setOpen(true)} aria-describedby={!cap.allowed ? `${id}-why` : undefined}>
            {label}
          </button>
          {!cap.allowed ? <span id={`${id}-why`}><DisabledReason reason={cap.reason} /></span> : null}
          <OutcomeMessage outcome={outcome} />
        </>
      ) : (
        <form
          className={styles.actionForm}
          onSubmit={async (e) => {
            e.preventDefault();
            const b = body();
            if (!b) return;
            const r = await submit({ ...b, rationale: rationale.trim() });
            if (r?.kind === "accepted") {
              setOpen(false);
              setRationale("");
            }
          }}
        >
          <fieldset disabled={pending} className={styles.fieldset}>
            <legend className={styles.legend}>
              {label}
              <span className={styles.endpoint} title="Suggested API endpoint (pset_final/docs/API.md)">
                {endpointOf(command).method} {endpointOf(command).path.replace("{id}", incident.id)}
              </span>
            </legend>
            {children}
            <div className="field">
              <label htmlFor={`${id}-r`}>{rationaleLabel}</label>
              <textarea id={`${id}-r`} className="textarea" required minLength={3} value={rationale} onChange={(e) => setRationale(e.target.value)} />
            </div>
            <OutcomeMessage outcome={outcome} />
            <div className="row">
              <button type="submit" className={btnCls} disabled={blocked || rationale.trim().length < 3} data-testid={`${testId}-submit`}>
                {pending ? "Submitting…" : submitLabel ?? label}
              </button>
              <button type="button" className="btn btn-quiet" onClick={() => setOpen(false)}>
                Cancel
              </button>
              {blocked ? <DisabledReason reason={reason} /> : null}
            </div>
          </fieldset>
        </form>
      )}
    </div>
  );
}
