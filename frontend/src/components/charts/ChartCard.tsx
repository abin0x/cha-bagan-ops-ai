"use client";

import { useState, type ReactNode } from "react";
import styles from "./charts.module.css";

export interface LegendItem {
  label: string;
  color: string; // CSS colour (var(--series-1))
  kind?: "line" | "rect" | "dashed";
}

export interface TableView {
  caption: string;
  columns: string[];
  rows: (string | number)[][];
  numeric?: boolean[];
}

/**
 * Chart frame: title, subtitle, legend (≥2 series), honesty badge for simulated
 * data, and a Chart / Table toggle so no value is reachable only by hover.
 */
export function ChartCard({
  title,
  subtitle,
  legend,
  simulated,
  table,
  actions,
  children,
  testId,
  className,
}: {
  title: string;
  subtitle?: ReactNode;
  legend?: LegendItem[];
  simulated?: boolean;
  table?: TableView;
  actions?: ReactNode;
  children: ReactNode;
  testId?: string;
  className?: string;
}) {
  const [view, setView] = useState<"chart" | "table">("chart");
  return (
    <section className={`${styles.card} ${className ?? ""}`} aria-label={title} data-testid={testId}>
      <header className={styles.cardHead}>
        <div className={styles.cardTitles}>
          <h2 className={styles.cardTitle}>{title}</h2>
          {subtitle ? <p className={styles.cardSub}>{subtitle}</p> : null}
        </div>
        <div className={styles.cardTools}>
          {simulated ? <span className={styles.simBadge} title="Traffic and error series are team-generated simulations">Simulated data</span> : null}
          {actions}
          {table ? (
            <div className={styles.toggle} role="group" aria-label={`${title}: view`}>
              <button type="button" aria-pressed={view === "chart"} onClick={() => setView("chart")}>Chart</button>
              <button type="button" aria-pressed={view === "table"} onClick={() => setView("table")}>Table</button>
            </div>
          ) : null}
        </div>
      </header>
      {legend && legend.length >= 2 && view === "chart" ? (
        <ul className={styles.legend} aria-label="Legend">
          {legend.map((l) => (
            <li key={l.label}>
              <span className={l.kind === "rect" ? styles.keyRect : l.kind === "dashed" ? styles.keyDashed : styles.keyLine} style={{ ["--key" as string]: l.color }} aria-hidden="true" />
              {l.label}
            </li>
          ))}
        </ul>
      ) : null}
      <div className={styles.cardBody}>
        {view === "chart" || !table ? (
          children
        ) : (
          <div className={styles.tableScroll}>
            <table className="table">
              <caption className="visually-hidden">{table.caption}</caption>
              <thead>
                <tr>{table.columns.map((c, i) => <th key={c} scope="col" className={table.numeric?.[i] ? "r" : undefined}>{c}</th>)}</tr>
              </thead>
              <tbody>
                {table.rows.map((r, i) => (
                  <tr key={i}>{r.map((cell, j) => (j === 0 ? <th key={j} scope="row" className="num">{cell}</th> : <td key={j} className={`num ${table.numeric?.[j] ? "r" : ""}`}>{cell}</td>))}</tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
