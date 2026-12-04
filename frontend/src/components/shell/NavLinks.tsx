"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Icon, type IconName } from "@/components/Icon";
import styles from "./shell.module.css";

interface NavItem {
  href: string;
  label: string;
  icon: IconName;
}

export const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: "Operate",
    items: [
      { href: "/overview", label: "Overview", icon: "grid" },
      { href: "/incidents", label: "Incidents", icon: "list" },
    ],
  },
  {
    label: "Investigate",
    items: [
      { href: "/diagnosis", label: "Diagnosis", icon: "layers" },
      { href: "/observations", label: "Observations", icon: "search" },
      { href: "/revisions", label: "Revisions", icon: "git" },
      { href: "/audit", label: "Audit trail", icon: "history" },
    ],
  },
  {
    label: "Configure",
    items: [
      { href: "/services", label: "Services", icon: "server" },
      { href: "/slo", label: "SLO & error budget", icon: "gauge" },
      { href: "/agent", label: "Agent & guardrails", icon: "bot" },
    ],
  },
  {
    label: "System",
    items: [
      { href: "/replays", label: "Replays", icon: "replay" },
      { href: "/platform-health", label: "Platform health", icon: "pulse" },
    ],
  },
];
const ALL = NAV_GROUPS.flatMap((g) => g.items.map((i) => ({ ...i, group: g.label })));
const isActive = (pathname: string, href: string) => pathname === href || pathname.startsWith(`${href}/`);

export function NavLinks() {
  const pathname = usePathname();
  return (
    <nav aria-label="Primary" className={styles.nav}>
      {NAV_GROUPS.map((g) => (
        <div key={g.label} className={styles.navGroup}>
          <span className={styles.navLabel}>{g.label}</span>
          <ul>
            {g.items.map((l) => {
              const active = isActive(pathname, l.href);
              return (
                <li key={l.href}>
                  <Link href={l.href} aria-current={active ? "page" : undefined} className={active ? styles.active : undefined}>
                    <Icon name={l.icon} size={16} />
                    <span>{l.label}</span>
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

export function PageContext() {
  const pathname = usePathname();
  const item = ALL.find((l) => isActive(pathname, l.href));
  const sub = item && pathname !== item.href ? decodeURIComponent(pathname.slice(item.href.length + 1)) : null;
  return (
    <div className={styles.crumbs}>
      <span className={styles.crumbOrg}>{item?.group ?? "Kolapata Pay"}</span>
      <span aria-hidden="true" className={styles.crumbSep}>/</span>
      {sub ? (
        <>
          <Link href={item!.href} className={styles.crumbLink}>{item!.label}</Link>
          <span aria-hidden="true" className={styles.crumbSep}>/</span>
          <span className={styles.crumbHere}>{sub}</span>
        </>
      ) : (
        <span className={styles.crumbHere}>{item?.label ?? "Console"}</span>
      )}
    </div>
  );
}
