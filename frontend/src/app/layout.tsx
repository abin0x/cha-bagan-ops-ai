import type { Metadata, Viewport } from "next";
import Link from "next/link";
import { cookies } from "next/headers";
import "@fontsource-variable/inter";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "./globals.css";
import { NavLinks, PageContext } from "@/components/shell/NavLinks";
import { KillSwitch } from "@/components/shell/KillSwitch";
import { SessionGate, SessionSwitcher } from "@/components/shell/SessionControls";
import { ThemeToggle, type ThemePref } from "@/components/shell/ThemeToggle";
import { ReadFailure } from "@/components/StateMessage";
import { Icon } from "@/components/Icon";
import { Time } from "@/components/Time";
import { getSession } from "@/lib/api/server";
import styles from "@/components/shell/shell.module.css";

export const metadata: Metadata = {
  title: { default: "CHA-BAGAN OPS AI", template: "%s · CHA-BAGAN OPS AI" },
  description: "Incident commander console for Kolapata Pay",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#12201a" },
    { media: "(prefers-color-scheme: dark)", color: "#0e1110" },
  ],
};

// Every page is authenticated and time-sensitive.
export const dynamic = "force-dynamic";

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const jar = await cookies();
  const raw = jar.get("cb_theme")?.value;
  const theme: ThemePref = raw === "light" || raw === "dark" ? raw : "system";
  const session = await getSession();
  const needsSession = !session.ok && session.kind === "denied";
  // The backend does not serve sessions yet: run read-only, every page states what is not served.
  const readOnly = !session.ok && session.kind === "not-served";

  return (
    <html lang="en" data-theme={theme === "system" ? undefined : theme} suppressHydrationWarning>
      <body>
        <a href="#main" className="skip-link">Skip to content</a>
        <div className={styles.app}>
          <aside className={styles.sidebar} aria-label="Console">
            <Link href="/overview" className={styles.brand}>
              <span className={styles.logo} aria-hidden="true"><Icon name="leaf" size={18} /></span>
              <span className={styles.brandText}>
                <strong>CHA-BAGAN</strong>
                <span>OPS AI · incident commander</span>
              </span>
            </Link>
            {session.ok || readOnly ? <NavLinks /> : null}
            <div className={styles.sideFoot}>
              <span className={styles.envDot} aria-hidden="true" />
              <span>
                <strong>{readOnly ? "Backend" : "Demo environment"}</strong>
                <br />
                {readOnly ? "Read-only until sessions are served" : "Demo sessions"}
              </span>
            </div>
          </aside>
          <div className={styles.column}>
            <header className={styles.header}>
              <PageContext />
              <div className={styles.right}>
                <ThemeToggle initial={theme} />
                {session.ok ? (
                  <>
                    <SessionSwitcher session={session.data} />
                    <KillSwitch session={session.data} />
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
            {needsSession ? (
              <SessionGate />
            ) : !session.ok && !readOnly ? (
              <main id="main" className={styles.main}>
                <ReadFailure result={session} what="operator session">
                  <p className="small" style={{ marginTop: 6 }}>
                    The console needs the API to establish who you are. Nothing below is shown until it answers.
                  </p>
                </ReadFailure>
              </main>
            ) : (
              <main id="main" className={styles.main}>
                {children}
              </main>
            )}
          </div>
        </div>
      </body>
    </html>
  );
}
