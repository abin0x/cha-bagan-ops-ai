import type { ReactNode } from "react";
import styles from "./charts.module.css";

export function StatTile({ label, value, unit, foot, testId }: { label: string; value: ReactNode; unit?: string; foot?: ReactNode; testId?: string }) {
  return (
    <div className={styles.tile} data-testid={testId}>
      <span className={styles.tileLabel}>{label}</span>
      <span className={styles.tileValue}>
        {value}
        {unit ? <span className={styles.tileUnit}>{unit}</span> : null}
      </span>
      {foot ? <span className={styles.tileFoot}>{foot}</span> : null}
    </div>
  );
}
