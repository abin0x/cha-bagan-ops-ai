"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { endSession, startDemoSession } from "@/lib/api/client";
import type { RoleId, Session } from "@/lib/api/types";
import styles from "./shell.module.css";

export const DEMO_ROLES: { id: RoleId; label: string; who: string; can: string }[] = [
  { id: "sre", label: "On-call SRE", who: "Nusrat Jahan", can: "Investigate, confirm/correct, take over, stop the agent, resume, close after verification." },
  { id: "platform", label: "Platform engineer", who: "Tanvir Ahmed", can: "Edit plans, approve exact revisions and PR diffs, set autonomy, operate the kill switch." },
  { id: "owner", label: "Service owner", who: "Farhana Akter", can: "Confirm or correct attribution for payments-api and checkout-api; review delegated plans." },
  { id: "manager", label: "Engineering manager", who: "Imran Chowdhury", can: "Read incidents, budgets, decisions and outcomes. No commands." },
];

export function SessionSwitcher({ session }: { session: Session }) {
  const router = useRouter();
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);

  return (
    <div className={styles.session}>
      <label htmlFor="demo-role" className={styles.sessionLabel}>
        <span className={styles.sessionWho} data-testid="session-actor">{session.actor.name}</span>
        <span className="visually-hidden"> — switch demo session role</span>
      </label>
      <select
        id="demo-role"
        className={`select ${styles.roleSelect}`}
        value={session.role}
        disabled={pending}
        data-testid="role-select"
        onChange={(e) => {
          const role = e.target.value;
          setError(null);
          start(async () => {
            const ok = await startDemoSession(role);
            if (!ok) setError("Could not switch session.");
            router.refresh();
          });
        }}
      >
        {DEMO_ROLES.map((r) => (
          <option key={r.id} value={r.id}>
            {r.label} (demo)
          </option>
        ))}
      </select>
      <button
        type="button"
        className="btn btn-quiet btn-sm"
        onClick={() =>
          start(async () => {
            await endSession();
            router.refresh();
          })
        }
      >
        Sign out
      </button>
      {error ? <span role="alert" className="small" style={{ color: "var(--red-ink)" }}>{error}</span> : null}
    </div>
  );
}

export function SessionGate() {
  const router = useRouter();
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <main id="main" className={styles.gate}>
      <h1>Choose a demo operator session</h1>
      <p className="muted">
        The server establishes a seeded demo session for the chosen role. Actor, role and scope come from the session; every command is
        authorized server-side.
      </p>
      <ul className={styles.gateList}>
        {DEMO_ROLES.map((r) => (
          <li key={r.id}>
            <button
              type="button"
              className={`btn ${styles.gateBtn}`}
              disabled={pending}
              data-testid={`start-${r.id}`}
              onClick={() =>
                start(async () => {
                  setError(null);
                  const ok = await startDemoSession(r.id);
                  if (!ok) setError("The API did not create a session. Is it running?");
                  router.refresh();
                })
              }
            >
              <strong>{r.label}</strong>
              <span>{r.who}</span>
              <span className="small muted">{r.can}</span>
            </button>
          </li>
        ))}
      </ul>
      {error ? <p role="alert" className="callout callout-red">{error}</p> : null}
    </main>
  );
}
