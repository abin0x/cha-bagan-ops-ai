"use client";

import { useState } from "react";
import { timeDhaka, TZ_LABEL } from "@/lib/format";
import { useWidth } from "./useWidth";
import styles from "./charts.module.css";

const PAD = { l: 56, r: 16, t: 12, b: 28 };

function niceMax(v: number) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  const m = v / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p;
}

/**
 * Time-bucketed columns: ≤24px wide, 4px rounded data end, square at the
 * baseline, 2px surface gap. Missing buckets are hatched, never zero.
 * Per-column hover tooltip with a full-height hit target.
 */
export function ColumnChart({
  points,
  format,
  label,
  bucketMs,
  height = 180,
  testId,
}: {
  points: { t: string; value: number | null }[];
  format: (v: number) => string;
  label: string;
  bucketMs: number;
  height?: number;
  testId?: string;
}) {
  const { ref, width } = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  if (!points.length) return null;
  const max = niceMax(Math.max(...points.map((p) => p.value ?? 0)) * 1.05);
  const iw = Math.max(10, width - PAD.l - PAD.r);
  const ih = height - PAD.t - PAD.b;
  const slot = iw / points.length;
  const bw = Math.max(1, Math.min(24, slot - 2));
  const y = (v: number) => PAD.t + (1 - v / max) * ih;
  const r = Math.min(4, bw / 2);
  const nX = Math.max(2, Math.min(6, Math.floor(iw / 120)));
  const hp = hover !== null ? points[hover] : null;

  return (
    <div ref={ref} className={styles.plotWrap} data-testid={testId}>
      <svg width={width} height={height} className={styles.svg} role="img" aria-label={label}>
        <defs>
          <pattern id="col-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="6" stroke="var(--hatch)" strokeWidth="2" />
          </pattern>
        </defs>
        {[0, max / 2, max].map((v, i) => (
          <g key={i}>
            <line x1={PAD.l} x2={width - PAD.r} y1={y(v)} y2={y(v)} className={i === 0 ? styles.axis : styles.grid} />
            <text x={PAD.l - 8} y={y(v) + 4} textAnchor="end" className={styles.tick}>{format(v)}</text>
          </g>
        ))}
        {Array.from({ length: nX + 1 }, (_, k) => Math.min(points.length - 1, Math.round(((points.length - 1) * k) / nX))).map((i, k) => (
          <text key={k} x={PAD.l + slot * i + slot / 2} y={height - 8} textAnchor={k === 0 ? "start" : k === nX ? "end" : "middle"} className={styles.tick}>
            {timeDhaka(points[i]!.t, false)}
          </text>
        ))}
        {points.map((p, i) => {
          const x = PAD.l + slot * i + (slot - bw) / 2;
          if (p.value === null) return <rect key={p.t} x={x} y={PAD.t} width={bw} height={ih} fill="url(#col-hatch)" />;
          const top = y(p.value);
          const h = Math.max(1, y(0) - top);
          const rr = Math.min(r, h);
          const d = `M${x},${y(0)} V${top + rr} Q${x},${top} ${x + rr},${top} H${x + bw - rr} Q${x + bw},${top} ${x + bw},${top + rr} V${y(0)} Z`;
          return <path key={p.t} d={d} fill="var(--series-1)" className={`${styles.bar} ${hover !== null && hover !== i ? styles.dim : ""}`} />;
        })}
        {points.map((p, i) => (
          <rect
            key={`hit-${p.t}`}
            x={PAD.l + slot * i}
            y={PAD.t}
            width={Math.max(slot, 1)}
            height={ih}
            fill="transparent"
            onPointerEnter={() => setHover(i)}
            onPointerLeave={() => setHover(null)}
          />
        ))}
      </svg>
      {hp ? (
        <div className={styles.tooltip} style={{ left: Math.min(Math.max(PAD.l + slot * hover! + slot, 8), width - 180), top: 0 }} role="status">
          <div className={styles.tipTime}>
            {timeDhaka(hp.t, false)}–{timeDhaka(new Date(Date.parse(hp.t) + bucketMs).toISOString(), false)} {TZ_LABEL}
          </div>
          <div className={styles.tipRow}>
            <strong>{hp.value === null ? "no data" : format(hp.value)}</strong>
            <span>{label}</span>
          </div>
        </div>
      ) : null}
    </div>
  );
}
