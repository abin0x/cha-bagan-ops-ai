import type { ReactNode } from "react";
import { Icon, type IconName } from "@/components/ui/Icon";
import styles from "./charts.module.css";

type Tone = "red" | "amber" | "green" | "neutral";

export function StatTile({ label, value, unit, foot, testId, icon, tone = "neutral" }: { label: string; value: ReactNode; unit?: string; foot?: ReactNode; testId?: string; icon?: IconName; tone?: Tone }) {
  return (
    <div className={styles.tile} data-testid={testId}>
      {icon ? (
        <span className={`${styles.tileIcon} ${styles[`tone_${tone}`]}`} aria-hidden="true">
          <Icon name={icon} size={18} />
        </span>
      ) : null}
      <span className={styles.tileBody}>
        <span className={styles.tileLabel}>{label}</span>
        <span className={styles.tileValue}>
          {value}
          {unit ? <span className={styles.tileUnit}>{unit}</span> : null}
        </span>
        {foot ? <span className={styles.tileFoot}>{foot}</span> : null}
      </span>
    </div>
  );
}
