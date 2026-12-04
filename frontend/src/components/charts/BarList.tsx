import styles from "./charts.module.css";

/** Ranked horizontal bars: one hue (magnitude), value labelled at the end, zero shown as a hairline. */
export function BarList({ rows, label, testId, sort = true }: { rows: { key: string; label: string; value: number }[]; label: string; testId?: string; sort?: boolean }) {
  const sorted = sort ? [...rows].sort((a, b) => b.value - a.value) : rows;
  const max = Math.max(1, ...sorted.map((r) => r.value));
  return (
    <ul className={styles.barList} aria-label={label} data-testid={testId}>
      {sorted.map((r) => (
        <li key={r.key} className={styles.barRow}>
          <span className={styles.barName} title={r.label}>{r.label}</span>
          <span className={styles.barTrack} aria-hidden="true">
            <span className={`${styles.barFill} ${r.value === 0 ? styles.zero : ""}`} style={{ display: "block", width: `${(r.value / max) * 100}%` }} />
          </span>
          <span className={styles.barVal}>{r.value}</span>
        </li>
      ))}
    </ul>
  );
}
