"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Dialog } from "@/components/ui/Dialog";
import { Icon } from "@/components/ui/Icon";
import { setKillSwitch, signOut } from "@/lib/django/client";
import type { DjangoKillSwitch, DjangoOperator } from "@/lib/django/types";
import styles from "@/components/layout/shell.module.css";
import own from "./django.module.css";

const ROLE_LABEL: Record<string, string> = { sre: "On-call SRE", platform: "Platform engineer", owner: "Service owner" };

/** Who is signed in to the Django backend, with their role(s), and sign-out. */
export function OperatorChip({ operator }: { operator: DjangoOperator }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  if (!operator.signedIn)
    return (
      <Link href="/sign-in" className="btn btn-sm btn-primary" data-testid="dj-sign-in-link">
        Sign in
      </Link>
    );
  const role = operator.noAccess ? "No incident role" : operator.rolesKnown ? operator.roles.map((r) => ROLE_LABEL[r] ?? r).join(" · ") : "Role shown once an incident is visible";
  const name = operator.actor ?? "Signed in";
  return (
    <div className={own.operator}>
      <span className={styles.userBtn} data-testid="dj-operator" style={{ cursor: "default" }}>
        <span className={styles.avatar} aria-hidden="true">{name.slice(0, 2).toUpperCase()}</span>
        <span className={styles.userText}>
          <strong data-testid="dj-operator-name">{name}</strong>
          <span data-testid="dj-operator-role">{role}</span>
        </span>
      </span>
      <button
        type="button"
        className="btn btn-sm btn-quiet"
        disabled={busy}
        data-testid="dj-sign-out"
        aria-label="Sign out"
        onClick={async () => {
          setBusy(true);
          await signOut();
          router.push("/sign-in");
          router.refresh();
        }}
      >
        <Icon name="logout" size={14} />
      </button>
    </div>
  );
}

/** POST /control/kill-switch (SRE only): stop or resume controlled recovery, with a recorded reason. */
export function DjangoKillSwitchButton({ control }: { control: DjangoKillSwitch }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const stopping = !control.active;
  return (
    <>
      <button type="button" className={`btn btn-sm ${stopping ? "btn-danger" : ""}`} onClick={() => (setError(null), setOpen(true))} data-testid="dj-kill-open">
        <Icon name="stop" size={12} />
        {stopping ? "Stop automation" : "Resume automation"}
      </button>
      <Dialog open={open} onClose={() => setOpen(false)} title={stopping ? "Stop automation" : "Resume automation"} tone={stopping ? "danger" : undefined} testId="dj-kill-dialog">
        <p className="small">
          {stopping ? "No new pull request, merge or apply is started while automation is stopped." : "Recovery continues from where each incident was held."} Control version {control.version}.
        </p>
        <div className="field">
          <label htmlFor="dj-kill-rationale">Reason (recorded with your name)</label>
          <textarea id="dj-kill-rationale" className="textarea" value={rationale} onChange={(e) => setRationale(e.target.value)} />
        </div>
        {error ? <p role="alert" className="callout callout-red small">{error}</p> : null}
        <div className="row">
          <span className="spacer" />
          <button type="button" className="btn" onClick={() => setOpen(false)}>Cancel</button>
          <button
            type="button"
            className={`btn ${stopping ? "btn-danger" : "btn-primary"}`}
            disabled={busy || !rationale.trim()}
            data-testid="dj-kill-confirm"
            onClick={async () => {
              setBusy(true);
              const out = await setKillSwitch(stopping, control.version, rationale.trim());
              setBusy(false);
              if (!out.ok) return setError(`${out.code}: ${out.message}`);
              setOpen(false);
              setRationale("");
              router.refresh();
            }}
          >
            {busy ? "Sending…" : stopping ? "Stop automation" : "Resume automation"}
          </button>
        </div>
      </Dialog>
    </>
  );
}
