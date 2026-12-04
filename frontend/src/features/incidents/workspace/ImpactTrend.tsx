"use client";

import { ChartCard } from "@/components/charts/ChartCard";
import { TimeSeriesChart, type TSSeries } from "@/components/charts/TimeSeriesChart";
import { pctOf, timeDhaka, TZ_LABEL } from "@/lib/format";
import type { Impact } from "@/lib/api/types";
import type { TSPoint } from "@/components/charts/TimeSeriesChart";

export function ImpactTrend({ impact }: { impact: Impact }) {
  const latency = impact.series_metric === "p99_ms";
  const hasRetry = !latency && impact.series.some((p) => p.retry_rate !== undefined && p.retry_rate !== null);
  const series: TSSeries[] = latency
    ? [{ key: "p99", label: "p99 latency", color: "var(--series-1)", area: true }]
    : [
        { key: "err", label: "Error rate", color: "var(--series-1)", area: !hasRetry },
        ...(hasRetry ? [{ key: "retry", label: "Retry share of attempts", color: "var(--series-2)", dashed: true }] : []),
      ];
  const fmt = latency ? (v: number) => `${Math.round(v)} ms` : (v: number) => pctOf(v);
  const pts: TSPoint[] = impact.series.map((p) => ({
    t: p.t,
    covered: p.covered,
    values: (latency ? { p99: p.p99_ms ?? null } : { err: p.error_rate, retry: p.retry_rate ?? null }) as Record<string, number | null>,
  }));
  const bucketMs = impact.series.length > 1 ? Date.parse(impact.series[1]!.t) - Date.parse(impact.series[0]!.t) : 60_000;
  const threshold = impact.slo.latency_threshold_ms ? { value: impact.slo.latency_threshold_ms, label: `${impact.slo.latency_threshold_ms} ms` } : undefined;
  const title = `${latency ? "Route p99 latency" : "Edge payment error rate"} with change events`;
  return (
    <ChartCard
      title={title}
      subtitle={`Times in ${TZ_LABEL}. Hatched bands are collection gaps, not zero.`}
      legend={series.map((s) => ({ label: s.label, color: s.color, kind: s.dashed ? "dashed" : "line" }))}
      testId="impact-trend"
      table={{
        caption: title,
        columns: ["Time", ...series.map((s) => s.label)],
        numeric: [false, ...series.map(() => true)],
        rows: pts.map((p) => [timeDhaka(p.t, false), ...series.map((s) => (p.covered && p.values[s.key] != null ? fmt(p.values[s.key]!) : "no data"))]),
      }}
    >
      <TimeSeriesChart
        points={pts}
        series={series}
        format={fmt}
        threshold={threshold}
        annotations={impact.annotations.map((a) => ({ t: a.t, label: a.label, kind: a.kind === "onset" ? "onset" : "event" }))}
        bucketMs={bucketMs}
        ariaLabel={title}
      />
      {impact.annotations.length ? (
        <ol className="xs muted" style={{ margin: "8px 0 0", paddingLeft: 18 }} aria-label="Change events">
          {impact.annotations.map((a, i) => (
            <li key={`${a.t}-${i}`}><span className="num">{timeDhaka(a.t, false)}</span> · {a.kind} · {a.label}</li>
          ))}
        </ol>
      ) : null}
    </ChartCard>
  );
}
