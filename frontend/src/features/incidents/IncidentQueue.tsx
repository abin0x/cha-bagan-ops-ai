"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useRef, useState, type KeyboardEvent } from "react";
import { AttributionTag, LifecycleTag, SeverityTag, SourceBadge } from "@/components/ui/StatusTags";
import { EmptyState } from "@/components/feedback/StateMessage";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { pct, ratio, windowDhaka } from "@/lib/format";
import type { IncidentList } from "@/lib/api/types";
import { matches, sortIncidents, STAGE_LABEL, STATUS_FILTERS, type Stage, type StatusFilter } from "./queueFilters";
import styles from "./queue.module.css";

export function IncidentQueue({ list, status, q, service, stage = null }: { list: IncidentList; status: StatusFilter; q: string; service: string; stage?: Stage | null }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [query, setQuery] = useState(q);
  const [copied, setCopied] = useState(false);
  const tbody = useRef<HTMLUListElement>(null);

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params.toString());
    if (value && !(key === "status" && value === "open")) next.set(key, value);
    else next.delete(key);
    const s = next.toString();
    router.replace(s ? `${pathname}?${s}` : pathname, { scroll: false });
  };

  const services = Array.from(new Set(list.items.map((i) => i.scope.service))).sort();
  const shown = sortIncidents(list.items.filter((i) => matches(i, status, q, service, stage)));
  const hiddenByScope = list.total - list.items.length;

  const onKey = (e: KeyboardEvent<HTMLUListElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp" && e.key !== "j" && e.key !== "k") return;
    const links = Array.from(tbody.current?.querySelectorAll<HTMLAnchorElement>("a[data-row-link]") ?? []);
    const idx = links.findIndex((a) => a === document.activeElement);
    const dir = e.key === "ArrowDown" || e.key === "j" ? 1 : -1;
    const next = links[Math.max(0, Math.min(links.length - 1, idx + dir))];
    if (next) {
      e.preventDefault();
      next.focus();
    }
  };

  return (
    <div className="stack">
      {stage ? (
        <div className="row" style={{ gap: 8 }} data-testid="stage-filter">
          <span className="small muted">Stage</span>
          <span className="tag tag-info">{STAGE_LABEL[stage]}</span>
          <button type="button" className="btn btn-quiet btn-sm" onClick={() => setParam("stage", "")}>
            Clear
          </button>
        </div>
      ) : null}
      <div className={styles.toolbar}>
        <div role="group" aria-label="Status filter" className={styles.segment}>
          {STATUS_FILTERS.map((f) => (
            <button
              key={f.id}
              type="button"
              aria-pressed={status === f.id}
              className={status === f.id ? styles.segOn : undefined}
              onClick={() => setParam("status", f.id)}
            >
              {f.label}
            </button>
          ))}
        </div>
        <form
          role="search"
          className={styles.search}
          onSubmit={(e) => {
            e.preventDefault();
            setParam("q", query.trim());
          }}
        >
          <label htmlFor="queue-q" className="visually-hidden">Search incidents</label>
          <input id="queue-q" className="input" type="search" placeholder="Search ID, journey, service, merchant…" value={query} onChange={(e) => setQuery(e.target.value)} />
          <button type="submit" className="btn btn-sm">Search</button>
        </form>
        <div className="field" style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
          <label htmlFor="queue-svc" className="small">Scope</label>
          <select id="queue-svc" className="select" style={{ width: "auto" }} value={service} onChange={(e) => setParam("service", e.target.value)}>
            <option value="">All services</option>
            {services.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </div>
        <span className="spacer" />
        <button
          type="button"
          className="btn btn-sm btn-quiet"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(window.location.href);
              setCopied(true);
              setTimeout(() => setCopied(false), 2000);
            } catch {
              setCopied(false);
            }
          }}
        >
          <Icon name="link" size={12} /> {copied ? "Link copied" : "Copy filtered link"}
        </button>
      </div>

      <p className="small muted" aria-live="polite">
        Showing {shown.length} of {list.items.length} visible incident{list.items.length === 1 ? "" : "s"} · observed <Time iso={list.observed_at} tz /> · <SourceBadge profile={list.source_profile} />
        {hiddenByScope > 0 ? <> · {hiddenByScope} outside your service scope hidden</> : null}
        <span className={styles.kbdHint}> · ↑/↓ moves between incidents</span>
      </p>

      {list.items.length === 0 ? (
        <EmptyState title="No incidents." testId="queue-empty">
          The current evaluation found no open incident in your scope. A healthy evaluation has no incident.
        </EmptyState>
      ) : shown.length === 0 ? (
        <EmptyState title="No incidents match these filters." testId="queue-nomatch">
          <button type="button" className="btn btn-sm" onClick={() => router.replace(pathname)}>Clear filters</button>
        </EmptyState>
      ) : (
        <ul ref={tbody} onKeyDown={onKey} className={styles.cards} data-testid="incident-queue" aria-label="Incidents, most severe open first">
          {shown.map((i) => (
            <li key={i.id} className={`${styles.card} ${i.held ? styles.heldRow : ""}`} data-sev={i.severity ?? "none"}>
              <div className={styles.cardTop}>
                <Link href={`/incidents/${i.id}`} data-row-link className={styles.rowLink}>
                  {i.id}
                </Link>
                {i.case_label ? <span className="tag tag-neutral" title="Team-generated scenario label">{i.case_label}</span> : null}
                <SeverityTag severity={i.severity} />
                <LifecycleTag lifecycle={i.lifecycle} />
                <span className={styles.hideNarrow}><AttributionTag attribution={i.attribution} /></span>
                <span className="spacer" />
                <span className={`${styles.meta} ${styles.hideNarrow}`}>
                  <span className={styles.who} aria-hidden="true">{(i.owner?.name ?? "?").split(/s+/).filter((w) => /^[A-Za-z]/.test(w)).slice(0, 2).map((w) => w[0]).join("").toUpperCase()}</span>
                  {i.owner ? i.owner.name : <span className="unknown">unassigned</span>}
                </span>
                <span className={`${styles.meta} ${styles.hideNarrow}`}>
                  <Icon name="clock" size={12} /> <Time iso={i.last_observation_at} />
                </span>
              </div>
              <Link href={`/incidents/${i.id}`} className={styles.title} tabIndex={-1}>{i.title}</Link>
              <div className={styles.cardBottom}>
                <span className={styles.chips}>
                  <span className={styles.chip}>{i.scope.service}</span>
                  <span className={styles.chip}>{i.journey}</span>
                  {i.scope.merchant ? <span className={styles.chip}>{i.scope.merchant}</span> : null}
                </span>
                <span className={styles.impact}>
                  {i.headline ? (
                    <>
                      <strong className="num">{ratio(i.headline.numerator, i.headline.denominator)}</strong> {i.headline.label} · {pct(i.headline.numerator, i.headline.denominator)} · {windowDhaka(i.headline.window)}
                    </>
                  ) : (
                    <span className="unknown">impact not measured</span>
                  )}
                </span>
              </div>
              <div className={styles.next}>
                {i.held ? <span className="tag tag-amber"><Icon name="pause" size={11} />Held</span> : <Icon name="arrow" size={12} />}
                <span><span className={styles.nextLabel}>Next:</span> {i.next_decision}</span>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
