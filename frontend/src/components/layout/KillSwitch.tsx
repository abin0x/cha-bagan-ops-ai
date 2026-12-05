"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Dialog } from "@/components/ui/Dialog";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { newIntentKey, sendCommand, type CommandOutcome } from "@/lib/api/client";
import type { Session } from "@/lib/api/types";
import styles from "./shell.module.css";

/** Global "Stop all agent writes". Deliberately separated from navigation. */
export function KillSwitch({ session }: { session: Session }) {
  const router = useRouter();
  const ks = session.kill_switch;
  const [open, setOpen] = useState(false);
  const [rationale, setRationale] = useState("");
  const [pending, setPending] = useState(false);
  const [outcome, setOutcome] = useState<CommandOutcome | null>(null);
  const key = useRef<string>("");

  const enabling = !ks.enabled;

  const submit = async () => {
    if (!key.current) key.current = newIntentKey();
    setPending(true);
    const r = await sendCommand({ incidentId: null, command: "kill-switch", body: { enabled: enabling, rationale: rationale.trim() }, key: key.current });
    setPending(false);
    setOutcome(r);
    if (r.kind === "accepted") {
      key.current = "";
      setOpen(false);
      setRationale("");
      router.refresh();
    }
  };

  return (
    <div className={styles.kill}>
      <button
        type="button"
        className={`btn btn-sm ${ks.enabled ? "" : "btn-danger"}`}
        aria-disabled={!ks.allowed}
        title={ks.allowed ? (ks.enabled ? "Lift the global stop" : "Stop all agent writes: every incident drops to L0") : ks.reason}
        data-testid="kill-switch-open"
        onClick={() => {
          setOutcome(null);
          setOpen(true);
        }}
      >
        <Icon name="stop" size={12} />
        {ks.enabled ? "Lift global stop" : "Stop agents"}
      </button>
      <Dialog open={open} onClose={() => setOpen(false)} title={enabling ? "Stop all agent writes" : "Lift the global stop"} tone="danger" testId="kill-switch-dialog">
        {enabling ? (
          <div className="callout callout-red small">
            <strong>Global scope.</strong> Every open incident drops to <strong>L0 · observe only</strong> in one step. No new write is dispatched.
            Effects already dispatched are reconciled by their stable effect ID; they are not re-sent.
          </div>
        ) : (
          <div className="callout callout-amber small">
            Lifting the stop does not raise autonomy. Incidents stay at L0 until an authorized engineer raises each one.
            {ks.changed_by ? (
              <>
                {" "}Stopped by {ks.changed_by.name} at <Time iso={ks.changed_at} tz />.
              </>
            ) : null}
          </div>
        )}
        {!ks.allowed ? (
          <p className="callout callout-amber small" role="status">
            {ks.reason} You are signed in as {session.role_label}.
          </p>
        ) : (
          <>
            <div className="field">
              <label htmlFor="ks-rationale">Reason (recorded with your name)</label>
              <textarea id="ks-rationale" className="textarea" value={rationale} onChange={(e) => setRationale(e.target.value)} />
            </div>
            {outcome && outcome.kind !== "accepted" ? (
              <p role="alert" className="callout callout-red small">{"message" in outcome ? outcome.message : "Failed."}</p>
            ) : null}
            <div className="row">
              <span className="spacer" />
              <button type="button" className="btn" onClick={() => setOpen(false)}>Cancel</button>
              <button type="button" className={`btn ${enabling ? "btn-danger" : "btn-primary"}`} disabled={pending || rationale.trim().length < 3} onClick={submit} data-testid="kill-switch-confirm">
                {pending ? "Submitting…" : enabling ? "Stop all agent writes" : "Lift global stop"}
              </button>
            </div>
          </>
        )}
      </Dialog>
    </div>
  );
}
