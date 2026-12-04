import styles from "@/components/feedback/feedback.module.css";

/** Skeleton in the shape of a page: header, KPI row, main and side panels. */
export default function Loading() {
  return (
    <div className={styles.skel} role="status" aria-live="polite" aria-label="Loading">
      <div className={styles.skelHead}>
        <div className="skeleton" style={{ width: 260, height: 30 }} />
        <div className="skeleton" style={{ width: "min(520px, 80%)", height: 16 }} />
      </div>
      <div className={styles.skelGrid}>
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="skeleton" style={{ height: 112, borderRadius: 14 }} />
        ))}
      </div>
      <div className={styles.skelRow}>
        <div className="skeleton" style={{ height: 340, borderRadius: 14 }} />
        <div className="skeleton" style={{ height: 340, borderRadius: 14 }} />
      </div>
      <span className="visually-hidden">Loading…</span>
    </div>
  );
}
