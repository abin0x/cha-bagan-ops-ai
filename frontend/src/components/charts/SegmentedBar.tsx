import styles from "./charts.module.css";

/** Tall part-to-whole bar with a legend carrying names, counts and shares. */
export function SegmentedBar({ parts, label, testId }: { parts: { key: string; label: string; count: number; color: string }[]; label: string; testId?: string }) {
  const total = parts.reduce((a, p) => a + p.count, 0);
  const share = (n: number) => (total ? `${Math.round((n / total) * 100)}%` : "—");
  return (
    <div data-testid={testId}>
      <div className={styles.seg} role="img" aria-label={`${label}: ${parts.map((p) => `${p.label} ${p.count}`).join(", ")}`}>
        {total === 0 ? <div style={{ flex: 1, background: "var(--chart-grid)" }} /> : parts.filter((p) => p.count > 0).map((p) => <div key={p.key} style={{ flex: p.count, background: p.color }} title={`${p.label}: ${p.count}`} />)}
      </div>
      <ul className={styles.segLegend}>
        {parts.map((p) => (
          <li key={p.key}>
            <span className={styles.keyRect} style={{ ["--key" as string]: p.color }} aria-hidden="true" />
            <span>{p.label}</span>
            <strong>{p.count}</strong>
            <span className="share">{share(p.count)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
