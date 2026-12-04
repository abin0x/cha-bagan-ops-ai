import type { ReactNode } from "react";
import styles from "./ui.module.css";

/** Page title, one-line purpose, actions, and (folded away) the API endpoints the page reads. */
export function PageHeader({ title, description, endpoints = [], actions }: { title: string; description?: ReactNode; endpoints?: string[]; actions?: ReactNode }) {
  return (
    <div className={styles.pageHead}>
      <div className={styles.pageTitle}>
        <h1>{title}</h1>
        {description ? <p className={styles.pageDesc}>{description}</p> : null}
      </div>
      <div className={styles.pageMeta}>
        {actions}
        {endpoints.length ? (
          <details className={styles.api}>
            <summary title="API endpoints this page reads">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M8 6 2 12l6 6M16 6l6 6-6 6" /></svg>
              API
            </summary>
            <div className={styles.apiPop}>
              <span className={styles.apiHead}>Reads from</span>
              {endpoints.map((e) => {
                const [m, ...p] = e.split(" ");
                return (
                  <span key={e} className={styles.endpoint}>
                    <b>{m}</b>
                    {p.join(" ")}
                  </span>
                );
              })}
            </div>
          </details>
        ) : null}
      </div>
    </div>
  );
}

export function Card({ title, subtitle, actions, children, flush, testId, className }: { title?: ReactNode; subtitle?: ReactNode; actions?: ReactNode; children: ReactNode; flush?: boolean; testId?: string; className?: string }) {
  return (
    <section className={`${styles.card} ${className ?? ""}`} data-testid={testId}>
      {title ? (
        <header className={styles.cardHead}>
          <div>
            <h2>{title}</h2>
            {subtitle ? <p className={styles.cardSub}>{subtitle}</p> : null}
          </div>
          {actions}
        </header>
      ) : null}
      <div className={flush ? styles.cardFlush : styles.cardBody}>{children}</div>
    </section>
  );
}

export function Metric({ label, value, foot, testId }: { label: string; value: ReactNode; foot?: ReactNode; testId?: string }) {
  return (
    <div className={styles.metric} data-testid={testId}>
      <span className={styles.metricLabel}>{label}</span>
      <span className={styles.metricValue}>{value}</span>
      {foot ? <span className={styles.metricFoot}>{foot}</span> : null}
    </div>
  );
}

export function Diff({ from, to }: { from: string | null; to: string | null }) {
  return (
    <span className={styles.diff}>
      <span className={styles.diffOld}>{from ?? "∅"}</span>
      <span aria-hidden="true">→</span>
      <span className="visually-hidden">changed to</span>
      <span className={styles.diffNew}>{to ?? "∅"}</span>
    </span>
  );
}

export { styles as ui };
