"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useTransition } from "react";
import type { OverviewRange } from "@/lib/api/types";
import styles from "./overview.module.css";

const RANGES: OverviewRange[] = ["1h", "6h", "24h", "72h"];

/** One filter row above every chart; state lives in the URL so views are shareable. */
export function OverviewFilters({ range, service, services }: { range: OverviewRange; service: string | null; services: string[] }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [pending, start] = useTransition();
  const set = (k: string, v: string | null) => {
    const next = new URLSearchParams(params.toString());
    if (v) next.set(k, v);
    else next.delete(k);
    start(() => router.replace(`${pathname}?${next.toString()}`, { scroll: false }));
  };
  return (
    <div className={styles.filters} role="toolbar" aria-label="Dashboard filters" aria-busy={pending}>
      <div className={styles.seg} role="group" aria-label="Time range">
        {RANGES.map((r) => (
          <button key={r} type="button" aria-pressed={range === r} onClick={() => set("range", r)} data-testid={`range-${r}`}>
            {r}
          </button>
        ))}
      </div>
      <label className={styles.svcLabel}>
        <span>Service</span>
        <select className="select" value={service ?? ""} onChange={(e) => set("service", e.target.value || null)} data-testid="service-filter">
          <option value="">All services</option>
          {services.map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
      </label>
      {pending ? <span className="xs muted">Updating…</span> : null}
    </div>
  );
}
