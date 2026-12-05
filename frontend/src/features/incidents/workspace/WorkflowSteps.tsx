"use client";

import { useState, type CSSProperties } from "react";
import { Icon } from "@/components/ui/Icon";
import type { AttributionStatus, Lifecycle } from "@/lib/api/types";
import styles from "./workspace.module.css";

const STEPS = [
  { key: "detect", label: "Detected", who: "SLO alert" },
  { key: "cause", label: "Confirm cause", who: "SRE or service owner" },
  { key: "fix", label: "Approve fix", who: "Platform engineer" },
  { key: "verify", label: "Verify recovery", who: "Agent + SRE" },
  { key: "close", label: "Closed", who: "SRE" },
] as const;

/** Where the incident stands, read straight from the server's lifecycle and attribution. */
function stage(lifecycle: Lifecycle, attribution: AttributionStatus): number {
  if (lifecycle === "RESOLVED") return 5;
  if (lifecycle === "EXECUTING" || lifecycle === "VERIFYING") return 3;
  if (lifecycle === "PLANNING" || lifecycle === "AWAITING_APPROVAL") return 2;
  if (attribution === "CONFIRMED" || attribution === "CORRECTED") return 2;
  return 1;
}

export function WorkflowSteps({ lifecycle, attribution, next }: { lifecycle: Lifecycle; attribution: AttributionStatus; next: string | null }) {
  const at = stage(lifecycle, attribution);
  const escalated = lifecycle === "ESCALATED";

  // When the server moves the incident forward (an approval, a recorded verification...), the
  // steps it passed fill in and the new step pulses once. First paint never animates.
  const [seen, setSeen] = useState(at);
  const [moved, setMoved] = useState<{ from: number; to: number; n: number } | null>(null);
  if (seen !== at) {
    setMoved(at > seen ? { from: seen, to: at, n: (moved?.n ?? 0) + 1 } : null);
    setSeen(at);
  }
  return (
    <section className={styles.flow} aria-label="Incident workflow" data-testid="workflow-steps">
      <ol className={styles.flowSteps}>
        {STEPS.map((s, i) => {
          const state = i < at ? "done" : i === at ? (escalated ? "blocked" : "now") : "todo";
          const filled = moved && i >= moved.from && i < moved.to;
          const arrived = moved && i === moved.to;
          const cls = [styles[`flow_${state}`], filled ? styles.flowFilled : "", arrived ? styles.flowArrived : ""].join(" ");
          return (
            <li
              key={filled || arrived ? `${s.key}-${moved!.n}` : s.key}
              className={cls}
              style={filled ? ({ "--flow-delay": `${(i - moved!.from) * 180}ms` } as CSSProperties) : undefined}
              aria-current={state === "now" || state === "blocked" ? "step" : undefined}
            >
              <span className={styles.flowDot} aria-hidden="true">
                {state === "done" ? <Icon name="check" size={12} /> : state === "blocked" ? <Icon name="alert" size={12} /> : i + 1}
              </span>
              <span className={styles.flowText}>
                <strong>{s.label}</strong>
                <span>{state === "blocked" ? "Escalated to a human" : s.who}</span>
              </span>
            </li>
          );
        })}
      </ol>
      <p className="visually-hidden" aria-live="polite" data-testid="workflow-moved">
        {moved ? `Moved to: ${STEPS[Math.min(moved.to, STEPS.length - 1)]!.label}` : ""}
      </p>
      {next ? (
        <p className={styles.flowNext}>
          <span className="eyebrow">Next</span> {next}
        </p>
      ) : null}
    </section>
  );
}
