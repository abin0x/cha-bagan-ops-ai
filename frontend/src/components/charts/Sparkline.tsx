import styles from "./charts.module.css";

/**
 * Word-sized trend: one 1.5px line, endpoint dot, no axes. Decorative beside a stated value.
 * `animate` draws the line in once on mount (a CSS stroke reveal; skipped under reduced motion);
 * `fill` adds a faint area under it.
 */
export function Sparkline({
  values,
  width = 96,
  height = 24,
  color = "var(--series-1)",
  label,
  animate = false,
  fill = false,
}: {
  values: number[];
  width?: number;
  height?: number;
  color?: string;
  label: string;
  animate?: boolean;
  fill?: boolean;
}) {
  if (values.length < 2) return null;
  const max = Math.max(...values);
  const min = Math.min(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => [2 + (i / (values.length - 1)) * (width - 6), 3 + (1 - (v - min) / span) * (height - 6)] as const);
  const d = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const [lx, ly] = pts.at(-1)!;
  return (
    <svg width={width} height={height} role="img" aria-label={label} style={{ display: "block", overflow: "visible" }}>
      {fill ? <path d={`${d} L${lx.toFixed(1)},${height} L${pts[0]![0].toFixed(1)},${height} Z`} fill={color} fillOpacity={0.1} className={animate ? styles.sparkFade : undefined} /> : null}
      <path d={d} fill="none" stroke={color} strokeWidth={1.5} strokeLinejoin="round" pathLength={1} className={animate ? styles.sparkDraw : undefined} />
      <circle cx={lx} cy={ly} r={2.5} fill={color} className={animate ? styles.sparkDot : undefined} />
    </svg>
  );
}
