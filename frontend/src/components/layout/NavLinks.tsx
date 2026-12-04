"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Icon } from "@/components/ui/Icon";
import { NAV_GROUPS, NAV_ITEMS, isActive } from "@/config/navigation";
import styles from "./shell.module.css";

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
                  <Link href={l.href} aria-current={active ? "page" : undefined} className={active ? styles.active : undefined} data-tip={l.label}>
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

/** Breadcrumbs from the navigation config: group / page / sub-path. */
export function PageContext() {
  const pathname = usePathname();
  const item = NAV_ITEMS.find((l) => isActive(pathname, l.href));
  const sub = item && pathname !== item.href ? decodeURIComponent(pathname.slice(item.href.length + 1)) : null;
  return (
    <nav aria-label="Breadcrumb" className={styles.crumbs}>
      <span className={styles.crumbOrg}>{item?.group ?? "Console"}</span>
      <Icon name="chevronRight" size={12} className={styles.crumbSep} />
      {sub ? (
        <>
          <Link href={item!.href} className={styles.crumbLink}>{item!.label}</Link>
          <Icon name="chevronRight" size={12} className={styles.crumbSep} />
          <span className={styles.crumbHere} aria-current="page">{sub}</span>
        </>
      ) : (
        <span className={styles.crumbHere} aria-current="page">{item?.label ?? "Home"}</span>
      )}
    </nav>
  );
}
