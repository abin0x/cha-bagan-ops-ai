"use client";

import { useRouter } from "next/navigation";
import { type ReactNode, useEffect, useRef, useState, useTransition } from "react";
import { Icon, type IconName } from "@/components/ui/Icon";
import { SITE } from "@/config/site";
import { endSession, startDemoSession } from "@/lib/api/client";
import type { RoleId, Session } from "@/lib/api/types";
import styles from "./shell.module.css";

export const DEMO_ROLES: { id: RoleId; label: string; icon: IconName; can: string }[] = [
  { id: "sre", label: "On-call SRE", icon: "pulse", can: "Confirm the cause, take over, stop all automation, close." },
  { id: "platform", label: "Platform engineer", icon: "server", can: "Approve fixes and PR merges, release actions." },
  { id: "owner", label: "Service owner", icon: "building", can: "Confirm the cause for their own services." },
  { id: "manager", label: "Engineering manager", icon: "trend", can: "Read only. No commands." },
];

const initials = (name: string) =>
  name
    .split(/[\s·]+/)
    .filter((w) => /^[A-Za-z]/.test(w))
    .slice(0, 2)
    .map((w) => w[0]!.toUpperCase())
    .join("");

/** Avatar button with a menu: who you are, switch demo role, sign out. */
/** User menu: demo role, appearance (passed in as `children`), sign out. */
export function SessionSwitcher({ session, children }: { session: Session; children?: ReactNode }) {
  const router = useRouter();
  const [pending, start] = useTransition();
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const role = DEMO_ROLES.find((r) => r.id === session.role);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => !root.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  const switchTo = (id: RoleId) =>
    start(async () => {
      setError(null);
      const ok = await startDemoSession(id);
      if (!ok) setError("Could not switch session.");
      setOpen(false);
      router.refresh();
    });

  return (
    <div className={styles.user} ref={root}>
      <button type="button" className={styles.userBtn} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)} data-testid="user-menu">
        <span className={styles.avatar} aria-hidden="true">{initials(session.actor.name)}</span>
        <span className={styles.userText}>
          <strong data-testid="session-actor">{session.actor.name}</strong>
          <span>{SITE.organisation} · demo</span>
        </span>
        <Icon name="chevronDown" size={14} />
      </button>
      {open ? (
        <div className={styles.menu} role="menu" aria-label="Session">
          <div className={styles.menuHead}>
            <span className={styles.avatarLg} aria-hidden="true">{initials(session.actor.name)}</span>
            <div>
              <strong>{session.actor.name}</strong>
              <span>{role?.label ?? session.role} · {SITE.organisation}</span>
            </div>
          </div>
          <span className={styles.menuLabel}>Switch demo role</span>
          {DEMO_ROLES.map((r) => (
            <button key={r.id} type="button" role="menuitemradio" aria-checked={r.id === session.role} disabled={pending} className={styles.menuItem} onClick={() => switchTo(r.id)} data-testid={`role-${r.id}`}>
              <Icon name={r.icon} size={15} />
              <span>{r.label}</span>
              {r.id === session.role ? <Icon name="check" size={14} className={styles.menuCheck} /> : null}
            </button>
          ))}
          {children ? (
            <>
              <hr className={styles.menuSep} />
              <div className={styles.menuRow}>
                <span>Appearance</span>
                {children}
              </div>
            </>
          ) : null}
          <hr className={styles.menuSep} />
          <button
            type="button"
            role="menuitem"
            className={styles.menuItem}
            disabled={pending}
            onClick={() =>
              start(async () => {
                await endSession();
                setOpen(false);
                router.refresh();
              })
            }
          >
            <Icon name="logout" size={15} />
            <span>Sign out</span>
          </button>
          {error ? <p role="alert" className={styles.menuError}>{error}</p> : null}
        </div>
      ) : null}
    </div>
  );
}

/** Sign-in: choose a seeded demo operator. Actor, role and scope then come from the server session. */
export function SessionGate() {
  const router = useRouter();
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <main id="main" className={styles.gate}>
      <div className={styles.gateCard}>
        <span className={styles.gateLogo} aria-hidden="true"><Icon name="leaf" size={22} /></span>
        <h1>Sign in to {SITE.name}</h1>
        <p className={styles.gateLead}>Choose a demo operator. Every command is authorized on the server for the role you pick.</p>
        <ul className={styles.gateList}>
          {DEMO_ROLES.map((r) => (
            <li key={r.id}>
              <button
                type="button"
                className={styles.gateBtn}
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
                <span className={styles.gateIcon}><Icon name={r.icon} size={18} /></span>
                <span className={styles.gateText}>
                  <strong>{r.label}</strong>
                  <span>{r.can}</span>
                </span>
                <Icon name="chevronRight" size={16} />
              </button>
            </li>
          ))}
        </ul>
        {error ? <p role="alert" className="callout callout-red small">{error}</p> : null}
        <p className={styles.gateFoot}>{SITE.organisation} · {SITE.environment} · demo sessions</p>
      </div>
    </main>
  );
}
