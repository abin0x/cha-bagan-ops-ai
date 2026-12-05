import Link from "next/link";
import { cookies } from "next/headers";
import { CommandPalette } from "@/components/layout/CommandPalette";
import { KillSwitch } from "@/components/layout/KillSwitch";
import { NavLinks, PageContext } from "@/components/layout/NavLinks";
import { SessionGate, SessionSwitcher } from "@/components/layout/SessionControls";
import { SidebarToggle } from "@/components/layout/SidebarToggle";
import { ThemeToggle, type ThemePref } from "@/components/layout/ThemeToggle";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { SITE } from "@/config/site";
import { getSession } from "@/lib/api/server";
import { djangoMode, getDjangoKillSwitch, getDjangoOperator } from "@/lib/django/server";
import { DjangoKillSwitchButton, OperatorChip } from "@/features/django/OperatorControls";
import styles from "@/components/layout/shell.module.css";

// Every page is authenticated and time-sensitive.
export const dynamic = "force-dynamic";

export default async function ConsoleLayout({ children }: { children: React.ReactNode }) {
  const jar = await cookies();
  const raw = jar.get("cb_theme")?.value;
  const theme: ThemePref = raw === "light" || raw === "dark" ? raw : "system";
  const collapsed = jar.get("cb_sidebar")?.value === "collapsed";
  const django = djangoMode();
  // Django mode: the operator signs in to the backend's own session; there is no console session API.
  const operator = django ? await getDjangoOperator() : null;
  const control = operator?.signedIn && operator.roles.includes("sre") ? await getDjangoKillSwitch() : null;
  const session = django ? ({ ok: false, kind: "not-served", status: 404, message: "", fetchedAt: "" } as const) : await getSession();
  const needsSession = !session.ok && session.kind === "denied";
  // The backend does not serve sessions yet: run read-only, every page states what is not served.
  const readOnly = !session.ok && session.kind === "not-served";

  if (needsSession) return <SessionGate />;

  return (
    <>
      <a href="#main" className="skip-link">Skip to content</a>
      <div className={styles.app} data-sidebar={collapsed ? "collapsed" : "open"}>
        <aside className={styles.sidebar} aria-label="Console">
          <Link href="/overview" className={styles.brand} title={SITE.name}>
            <span className={styles.logo} aria-hidden="true"><Icon name="leaf" size={16} /></span>
            <span className={styles.brandText}>
              <strong>{SITE.name}</strong>
              <span>{SITE.product}</span>
            </span>
          </Link>
          <CommandPalette />
          {session.ok || readOnly ? <NavLinks /> : null}
          <div className={styles.sideFoot} title={operator ? "Incidents run on the Django session API" : readOnly ? "Read-only: the backend does not serve sessions yet" : "Connected to the API"}>
            <span className={`${styles.envDot} ${readOnly && !operator ? styles.envDotAmber : ""}`} aria-hidden="true" />
            <span className={styles.sideFootText}>{operator ? "Django" : readOnly ? "Read-only" : "Connected"} · {SITE.environment}</span>
          </div>
        </aside>
        <div className={styles.column}>
          <header className={styles.header}>
            <SidebarToggle initial={collapsed} />
            <PageContext />
            <div className={styles.right}>
              {session.ok && session.data.demo ? (
                <span className={`${styles.source} ${styles.sourceSim}`} data-testid="data-source" data-source="demo" title="The development API answers on the backend contracts from sample data. Figures are simulated. Pages refresh as incidents change.">
                  <span className={styles.liveDot} aria-hidden="true" />
                  Demo data
                </span>
              ) : session.ok || operator?.signedIn ? (
                <span className={styles.live} title="Pages refresh as incidents change">
                  <span className={styles.liveDot} aria-hidden="true" />
                  Live
                </span>
              ) : null}
              {operator ? (
                <>
                  <ThemeToggle initial={theme} />
                  {control?.ok ? <DjangoKillSwitchButton control={control.data} /> : null}
                  <OperatorChip operator={operator} />
                </>
              ) : session.ok ? (
                <>
                  <KillSwitch session={session.data} />
                  <SessionSwitcher session={session.data}>
                    <ThemeToggle initial={theme} />
                  </SessionSwitcher>
                </>
              ) : readOnly ? (
                <>
                <ThemeToggle initial={theme} />
                <span className={styles.source} data-testid="read-only" data-source="backend" title="Reads come from the Django API. It serves no console session, so this console sends no command; signed-in work happens in the operator workspace.">
                  <span className="dot dot-green" aria-hidden="true" />
                  Django API · read-only
                </span>
                </>
              ) : null}
            </div>
          </header>
          {control?.ok && control.data.active ? (
            <div className={styles.banner} role="status" data-testid="dj-kill-banner">
              <Icon name="stop" />
              Automation stopped: no new pull request, merge or apply starts until an SRE resumes it.
            </div>
          ) : null}
          {session.ok && session.data.kill_switch.enabled ? (
            <div className={styles.banner} role="status" data-testid="kill-banner">
              <Icon name="stop" />
              Global stop: all agent writes are stopped, every incident at L0.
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
                  The console needs the API to know who you are.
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
