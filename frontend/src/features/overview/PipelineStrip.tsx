"use client";

import Link from "next/link";
import { useState } from "react";
import { AnimatedNumber } from "@/components/charts/AnimatedNumber";
import { Icon } from "@/components/ui/Icon";
import type { Overview } from "@/lib/api/types";
import styles from "./overview.module.css";

/**
 * Where every open incident is right now: the overview's own `lifecycle` groups, in the order the
 * backend sends them, with the backend's labels. Nothing is computed beyond a share of the total.
 * The development API groups by agent / human / verifying / escalated; the Django backend by
 * investigating / human / recovering / resting. Groups an incident moves through form the flow;
 * groups it rests in (escalated, resting) sit apart. When a count changes on the next refresh, that
 * stage counts to its new value and flashes once, so motion always marks a real transition.
 */
const META: Record<string, { step: string; hint?: string; tone: string; aside?: boolean }> = {
  agent: { step: "Diagnose & act", hint: "Detecting, attributing, planning or executing", tone: "accent" },
  investigating: { step: "Investigate", hint: "Detecting, attributing or planning", tone: "accent" },
  human: { step: "Decide", hint: "A cause to confirm or a fix to approve", tone: "warning" },
  verifying: { step: "Verify", hint: "Recovery is held and measured", tone: "good" },
  recovering: { step: "Recover", hint: "Executing the fix or verifying it", tone: "good" },
  escalated: { step: "Escalated", hint: "Handed to a human commander", tone: "critical", aside: true },
  resting: { step: "Resting", hint: "Attributed, no plan running", tone: "neutral", aside: true },
};

type Part = Overview["lifecycle"][number];

export function PipelineStrip({ lifecycle, filterable }: { lifecycle: Overview["lifecycle"]; filterable: boolean }) {
  const total = lifecycle.reduce((n, l) => n + l.count, 0);
  const flow = lifecycle.filter((l) => !META[l.key]?.aside);
  const aside = lifecycle.filter((l) => META[l.key]?.aside);

  // Bump a stage's flash key when its count differs from the previous render.
  const [prev, setPrev] = useState(lifecycle);
  const [flash, setFlash] = useState<Record<string, number>>({});
  if (prev !== lifecycle) {
    const next = { ...flash };
    for (const l of lifecycle) {
      const before = prev.find((p) => p.key === l.key)?.count;
      if (before !== undefined && before !== l.count) next[l.key] = (next[l.key] ?? 0) + 1;
    }
    setPrev(lifecycle);
    setFlash(next);
  }

  const stage = (part: Part, i: number | null) => {
    const m = META[part.key] ?? { step: part.key, tone: "neutral" };
    const share = total ? part.count / total : 0;
    return (
      <Link
        key={part.key}
        href={filterable ? `/incidents?stage=${encodeURIComponent(part.key)}` : "/incidents"}
        className={`${styles.stage} ${part.count === 0 ? styles.stageEmpty : ""}`}
        data-testid={`pipeline-${part.key}`}
        data-stage={part.key}
        aria-label={`${part.label}: ${part.count} of ${total} open incidents`}
      >
        {flash[part.key] ? <span key={flash[part.key]} className={styles.stageFlash} aria-hidden="true" data-testid="stage-flash" /> : null}
        <span className={styles.stageTop}>
          {i !== null ? (
            <span className={styles.stageNum}>{i + 1}</span>
          ) : m.tone === "critical" ? (
            <Icon name="alert" size={12} className={styles.stageAlert} />
          ) : (
            <Icon name="clock" size={12} />
          )}
          <span className={styles.stageStep}>{m.step}</span>
        </span>
        <span className={styles.stageCount} data-testid="stage-count">
          <AnimatedNumber value={part.count} />
        </span>
        <span className={styles.stageLabel}>{part.label}</span>
        <span className={styles.stageBar} aria-hidden="true">
          <span style={{ transform: `scaleX(${share})` }} data-tone={m.tone} />
        </span>
        {m.hint ? <span className={styles.stageHint}>{m.hint}</span> : null}
      </Link>
    );
  };

  return (
    <section className={styles.pipeline} aria-labelledby="pipeline-h" data-testid="pipeline">
      <header className={styles.pipelineHead}>
        <h2 id="pipeline-h">Incident pipeline</h2>
        <span className="xs muted">{total} open · where each one is now</span>
      </header>
      <div className={`${styles.pipelineRow} ${aside.length ? "" : styles.pipelineRowFull}`}>
        <ol className={styles.flowStages} style={{ gridTemplateColumns: `repeat(${Math.max(1, flow.length)}, minmax(0, 1fr))` }}>
          {flow.map((part, i) => (
            <li key={part.key}>
              {stage(part, i)}
              {i < flow.length - 1 ? <Icon name="chevronRight" size={16} className={styles.flowArrow} /> : null}
            </li>
          ))}
        </ol>
        {aside.length ? <div className={styles.offRamp}>{aside.map((part) => stage(part, null))}</div> : null}
      </div>
    </section>
  );
}
