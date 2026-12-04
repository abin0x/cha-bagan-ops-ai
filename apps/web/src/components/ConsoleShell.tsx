"use client";

import { Activity, AudioLines, ChevronRight, CircleHelp, Clock3, Leaf, List, Play } from "lucide-react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import styles from "./ConsoleShell.module.css";

const destinations = [
  { href: "/incidents", label: "Incidents", icon: List },
  { href: "/replays", label: "Replays", icon: Play },
  { href: "/platform-health", label: "Platform health", icon: Activity },
] as const;

export function ConsoleShell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const search = useSearchParams();
  const fixture = search.get("mode") === "fixture";
  const active = destinations.find(({ href }) => path === href || path.startsWith(`${href}/`)) ?? destinations[0];
  const sourceSuffix = fixture ? "?mode=fixture" : "";

  return (
    <div className={styles.shell}>
      <aside className={styles.sidebar} aria-label="Operator console">
        <Link href={`/incidents${sourceSuffix}`} className={styles.brand} aria-label="CHA-BAGAN OPS AI home">
          <span className={styles.mark}><Leaf size={21} aria-hidden="true" strokeWidth={2.2} /></span>
          <span>CHA-BAGAN <strong>OPS AI</strong><small>Kolapata Pay</small></span>
        </Link>
        <nav className={styles.navigation} aria-label="Primary navigation">
          {destinations.map(({ href, icon: Icon, label }) => (
            <Link key={href} href={`${href}${sourceSuffix}`} aria-current={active.href === href ? "page" : undefined}>
              <Icon size={18} aria-hidden="true" />
              <span>{label}</span>
            </Link>
          ))}
        </nav>
        <div className={styles.sidebarFooter}>
          <span className={styles.signal}><AudioLines size={17} aria-hidden="true" /></span>
          <div><strong>Operator console</strong><small>Payments reliability</small></div>
        </div>
      </aside>
      <div className={styles.column}>
        <header className={styles.topbar}>
          <div className={styles.breadcrumb}><span>Workspace</span><ChevronRight size={14} aria-hidden="true" /><strong>{active.label}</strong></div>
          <div className={styles.context}>
            <span className={styles.timezone} title="Asia/Dhaka (UTC+6)"><Clock3 size={15} aria-hidden="true" /> UTC+6</span>
            <span className={styles.mode} data-fixture={fixture}><span aria-hidden="true" />{fixture ? "Fixture mode" : "Live mode"}</span>
            <Link className={styles.switchMode} href={`${active.href}${fixture ? "" : "?mode=fixture"}`} prefetch={false}>
              <CircleHelp size={15} aria-hidden="true" />{fixture ? "Switch to live" : "Open fixture demo"}
            </Link>
          </div>
        </header>
        <main className={styles.main} id="main-content" tabIndex={-1}>{children}</main>
      </div>
    </div>
  );
}
