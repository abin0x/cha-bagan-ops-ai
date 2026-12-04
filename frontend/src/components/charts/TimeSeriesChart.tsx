"use client";

import { useMemo, useState, type KeyboardEvent, type PointerEvent } from "react";
import { timeDhaka, TZ_LABEL } from "@/lib/format";
import { useWidth } from "./useWidth";
import styles from "./charts.module.css";

export interface TSSeries {
  key: string;
  label: string;
  color: string;
  area?: boolean;
  dashed?: boolean;
}
export interface TSPoint {
  t: string;
  covered: boolean;
  values: Record<string, number | null>;
}
export interface TSAnnotation {
  t: string;
  label: string;
  kind?: "event" | "onset";
}

const PAD = { l: 56, r: 64, t: 28, b: 28 };

function niceMax(v: number): number {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  const m = v / p;
  const step = m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10;
  return step * p;
}

/**
 * Interactive time series: one y-axis, 2px lines, a 10% area wash for a lone
 * series, gaps drawn as hatched bands (never interpolated), a crosshair that
 * snaps to the nearest bucket and one tooltip listing every series. Keyboard:
 * focus the plot, ←/→ to move, Home/End, Esc to clear.
 */
export function TimeSeriesChart({
  points,
  series,
  format,
  height = 240,
  threshold,
  annotations = [],
  bucketMs = 60_000,
  ariaLabel,
  testId,
  minMax,
}: {
  points: TSPoint[];
  series: TSSeries[];
  format: (v: number) => string;
  height?: number;
  threshold?: { value: number; label: string };
  annotations?: TSAnnotation[];
  bucketMs?: number;
  ariaLabel: string;
  testId?: string;
  minMax?: number;
}) {
  const { ref, width } = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);

  const geom = useMemo(() => {
    const times = points.map((p) => Date.parse(p.t));
    const t0 = Math.min(...times);
    const t1 = Math.max(...times) + bucketMs;
    let vmax = threshold?.value ?? 0;
    for (const p of points) for (const s of series) {
      const v = p.covered ? p.values[s.key] : null;
      if (v !== null && v !== undefined && v > vmax) vmax = v;
    }
    const yMax = niceMax(Math.max(vmax * 1.08, minMax ?? 0));
    const iw = Math.max(10, width - PAD.l - PAD.r);
    const ih = height - PAD.t - PAD.b;
    const x = (t: number) => PAD.l + ((t - t0) / (t1 - t0)) * iw;
    const xc = (i: number) => x(times[i]! + bucketMs / 2);
    const y = (v: number) => PAD.t + (1 - v / yMax) * ih;
    return { times, t0, t1, yMax, iw, ih, x, xc, y };
  }, [points, series, width, height, threshold, bucketMs, minMax]);

  if (points.length === 0) return <p className="unknown small">No samples in this window.</p>;

  const { times, t0, t1, yMax, ih, x, xc, y } = geom;
  const val = (p: TSPoint, k: string) => (p.covered ? (p.values[k] ?? null) : null);

  const paths = series.map((s) => {
    const segs: { d: string; area: string }[] = [];
    let cur: [number, number][] = [];
    const flush = () => {
      if (!cur.length) return;
      const d = cur.map(([px, py], i) => `${i ? "L" : "M"}${px.toFixed(1)},${py.toFixed(1)}`).join(" ");
      const base = y(0).toFixed(1);
      const area = `${d} L${cur.at(-1)![0].toFixed(1)},${base} L${cur[0]![0].toFixed(1)},${base} Z`;
      segs.push({ d, area });
      cur = [];
    };
    points.forEach((p, i) => {
      const v = val(p, s.key);
      if (v === null) flush();
      else cur.push([xc(i), y(v)]);
    });
    flush();
    return { s, segs };
  });

  const gaps = points.map((p, i) => ({ p, i })).filter(({ p }) => !p.covered);
  const ticksY = [0, yMax / 2, yMax];
  const nX = Math.max(2, Math.min(7, Math.floor(geom.iw / 110)));
  const ticksX = Array.from({ length: nX + 1 }, (_, k) => t0 + ((t1 - t0) * k) / nX);
  // A short window gives several ticks inside one minute; a label is drawn once, not repeated.
  const tickLabels = ticksX.map((t) => timeDhaka(new Date(t).toISOString(), false));
  const last = points.length - 1;
  const primary = series[0]!;
  const lastVal = val(points[last]!, primary.key);

  const pick = (clientX: number, rect: DOMRect) => {
    const px = clientX - rect.left;
    let best = 0;
    let bd = Infinity;
    for (let i = 0; i < points.length; i++) {
      const d = Math.abs(xc(i) - px);
      if (d < bd) {
        bd = d;
        best = i;
      }
    }
    return best;
  };
  const onMove = (e: PointerEvent<SVGRectElement>) => setHover(pick(e.clientX, (e.currentTarget.ownerSVGElement as SVGSVGElement).getBoundingClientRect()));
  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    const cur = hover ?? last;
    if (e.key === "ArrowRight") setHover(Math.min(last, cur + 1));
    else if (e.key === "ArrowLeft") setHover(Math.max(0, cur - 1));
    else if (e.key === "Home") setHover(0);
    else if (e.key === "End") setHover(last);
    else if (e.key === "Escape") setHover(null);
    else return;
    e.preventDefault();
  };

  const hp = hover !== null ? points[hover] : null;
  const tipLeft = hover !== null ? Math.min(Math.max(xc(hover) + 12, 8), width - 190) : 0;

  return (
    <div ref={ref} className={styles.plotWrap} data-testid={testId}>
      <svg
        width={width}
        height={height}
        className={styles.svg}
        role="img"
        aria-label={`${ariaLabel}. Use left and right arrow keys to read values.`}
        tabIndex={0}
        onKeyDown={onKey}
        onBlur={() => setHover(null)}
      >
        <defs>
          <pattern id="ts-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="6" stroke="var(--hatch)" strokeWidth="2" />
          </pattern>
        </defs>
        {ticksY.map((v, i) => (
          <g key={i}>
            <line x1={PAD.l} x2={width - PAD.r} y1={y(v)} y2={y(v)} className={i === 0 ? styles.axis : styles.grid} />
            <text x={PAD.l - 8} y={y(v) + 4} textAnchor="end" className={styles.tick}>{format(v)}</text>
          </g>
        ))}
        {ticksX.map((t, i) => (
          <text key={i} x={x(t)} y={height - 8} textAnchor={i === 0 ? "start" : i === nX ? "end" : "middle"} className={styles.tick}>
            {i > 0 && tickLabels[i] === tickLabels[i - 1] ? "" : tickLabels[i]}
          </text>
        ))}
        {gaps.map(({ p, i }) => (
          <g key={p.t}>
            <rect x={x(times[i]!)} y={PAD.t} width={Math.max(3, x(times[i]! + bucketMs) - x(times[i]!))} height={ih} fill="url(#ts-hatch)" />
          </g>
        ))}
        {gaps.length ? (
          <text x={x(times[gaps[0]!.i]!) + 4} y={PAD.t + 12} className={styles.gapLabel}>no data</text>
        ) : null}
        {threshold ? (
          <g>
            <line x1={PAD.l} x2={width - PAD.r} y1={y(threshold.value)} y2={y(threshold.value)} className={styles.threshold} />
            <text x={width - PAD.r + 6} y={y(threshold.value) + 4} className={styles.thresholdLabel}>{threshold.label}</text>
          </g>
        ) : null}
        {annotations.map((a, i) => {
          const ax = x(Date.parse(a.t));
          if (ax < PAD.l || ax > width - PAD.r) return null;
          return (
            <g key={`${a.t}-${i}`}>
              <line x1={ax} x2={ax} y1={PAD.t - 6} y2={PAD.t + ih} className={a.kind === "onset" ? styles.annOnset : styles.ann} />
              <text x={ax + 4} y={PAD.t - 10 + (i % 2) * 0} className={styles.annLabel} transform={`translate(0 ${-(i % 2) * 0})`}>
                {i % 2 === 0 ? a.label : ""}
              </text>
              {i % 2 === 1 ? <text x={ax + 4} y={PAD.t + 10} className={styles.annLabel}>{a.label}</text> : null}
            </g>
          );
        })}
        {paths.map(({ s, segs }) =>
          segs.map((seg, i) => (
            <g key={`${s.key}-${i}`}>
              {s.area && series.length === 1 ? <path d={seg.area} fill={s.color} opacity={0.1} /> : null}
              <path d={seg.d} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" strokeDasharray={s.dashed ? "5 4" : undefined} />
            </g>
          )),
        )}
        {lastVal !== null ? (
          <g>
            <circle cx={xc(last)} cy={y(lastVal)} r={6} fill="var(--chart-surface)" />
            <circle cx={xc(last)} cy={y(lastVal)} r={4} fill={primary.color} />
            <text x={xc(last) + 8} y={y(lastVal) + 4} className={styles.endLabel}>{format(lastVal)}</text>
          </g>
        ) : null}
        {hp ? (
          <g pointerEvents="none">
            <line x1={xc(hover!)} x2={xc(hover!)} y1={PAD.t} y2={PAD.t + ih} className={styles.crosshair} />
            {series.map((s) => {
              const v = val(hp, s.key);
              return v === null ? null : (
                <g key={s.key}>
                  <circle cx={xc(hover!)} cy={y(v)} r={6} fill="var(--chart-surface)" />
                  <circle cx={xc(hover!)} cy={y(v)} r={4} fill={s.color} />
                </g>
              );
            })}
          </g>
        ) : null}
        <rect x={PAD.l} y={PAD.t} width={Math.max(0, width - PAD.l - PAD.r)} height={ih} fill="transparent" onPointerMove={onMove} onPointerLeave={() => setHover(null)} />
      </svg>
      {hp ? (
        <div className={styles.tooltip} style={{ left: tipLeft, top: PAD.t }} role="status" aria-live="polite" data-testid="chart-tooltip">
          <div className={styles.tipTime}>
            {timeDhaka(hp.t, false)}–{timeDhaka(new Date(Date.parse(hp.t) + bucketMs).toISOString(), false)} {TZ_LABEL}
          </div>
          {series.map((s) => {
            const v = val(hp, s.key);
            return (
              <div key={s.key} className={styles.tipRow}>
                <span className={styles.tipKey} style={{ ["--key" as string]: s.color }} aria-hidden="true" />
                <strong>{v === null ? "no data" : format(v)}</strong>
                <span>{s.label}</span>
              </div>
            );
          })}
          {!hp.covered ? <div className={styles.tipNote}>Collection gap: no samples</div> : null}
        </div>
      ) : null}
    </div>
  );
}
