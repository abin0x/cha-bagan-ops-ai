import Link from "next/link";
import { cookies } from "next/headers";
import { CommandPalette } from "@/components/layout/CommandPalette";
import { KillSwitch } from "@/components/layout/KillSwitch";
import { NavLinks, PageContext } from "@/components/layout/NavLinks";
import { SessionGate, SessionSwitcher } from "@/components/layout/SessionControls";
import { ThemeToggle, type ThemePref } from "@/components/layout/ThemeToggle";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { SITE } from "@/config/site";
import { getSession } from "@/lib/api/server";
import styles from "@/components/layout/shell.module.css";

// Every page is authenticated and time-sensitive.
export const dynamic = "force-dynamic";

export default async function ConsoleLayout({ children }: { children: React.ReactNode }) {
  const raw = (await cookies()).get("cb_theme")?.value;
  const theme: ThemePref = raw === "light" || raw === "dark" ? raw : "system";
  const session = await getSession();
  const needsSession = !session.ok && session.kind === "denied";
  // The backend does not serve sessions yet: run read-only, every page states what is not served.
  const readOnly = !session.ok && session.kind === "not-served";

  if (needsSession) return <SessionGate />;

  return (
    <>
      <a href="#main" className="skip-link">Skip to content</a>
      <div className={styles.app}>
        <aside className={styles.sidebar} aria-label="Console">
          <Link href="/overview" className={styles.brand}>
            <span className={styles.logo} aria-hidden="true"><Icon name="leaf" size={18} /></span>
            <span className={styles.brandText}>
              <strong>{SITE.name}</strong>
              <span>{SITE.product}</span>
            </span>
          </Link>
          <div className={styles.workspace}>
            <Icon name="building" size={14} />
            <span>{SITE.organisation}</span>
            <span className={styles.envPill}>{SITE.environment}</span>
          </div>
          <CommandPalette />
          {session.ok || readOnly ? <NavLinks /> : null}
          <div className={styles.sideFoot}>
            <span className={`${styles.envDot} ${readOnly ? styles.envDotAmber : ""}`} aria-hidden="true" />
            <span>
              <strong>{readOnly ? "Backend · read-only" : "All systems operational"}</strong>
              <span>{readOnly ? "Sessions not served yet" : "Demo environment"}</span>
            </span>
          </div>
        </aside>
        <div className={styles.column}>
          <header className={styles.header}>
            <PageContext />
            <div className={styles.right}>
              <span className={styles.live} title="Pages refresh from the API as incidents change">
                <span className={styles.liveDot} aria-hidden="true" />
                Live
              </span>
              <ThemeToggle initial={theme} />
              {session.ok ? (
                <>
                  <KillSwitch session={session.data} />
                  <SessionSwitcher session={session.data} />
                </>
              ) : readOnly ? (
                <span className="tag tag-neutral" data-testid="read-only" title="The backend does not serve GET /session yet, so no command can be sent.">
                  Read-only · no operator session
                </span>
              ) : null}
            </div>
          </header>
          {session.ok && session.data.kill_switch.enabled ? (
            <div className={styles.banner} role="status" data-testid="kill-banner">
              <Icon name="stop" />
              Global stop active: all agent writes stopped, every incident at L0.
              {session.data.kill_switch.changed_by ? (
                <span style={{ fontWeight: 400 }}>
                  Set by {session.data.kill_switch.changed_by.name} at <Time iso={session.data.kill_switch.changed_at} tz />.
                </span>
              ) : null}
            </div>
          ) : null}
          <main id="main" className={styles.main}>
            {!session.ok && !readOnly ? (
              <ReadFailure result={session} what="operator session">
                <p className="small" style={{ marginTop: 6 }}>
                  The console needs the API to establish who you are. Nothing below is shown until it answers.
                </p>
              </ReadFailure>
            ) : (
              children
            )}
          </main>
        </div>
      </div>
    </>
  );
}
