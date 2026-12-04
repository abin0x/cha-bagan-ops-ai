"use client";

import Link from "next/link";
import { BarList } from "@/components/charts/BarList";
import { ChartCard } from "@/components/charts/ChartCard";
import { ColumnChart } from "@/components/charts/ColumnChart";
import { SegmentedBar } from "@/components/charts/SegmentedBar";
import { Sparkline } from "@/components/charts/Sparkline";
import { StatTile } from "@/components/charts/StatTile";
import { TimeSeriesChart } from "@/components/charts/TimeSeriesChart";
import { Icon, type IconName } from "@/components/ui/Icon";
import { LifecycleTag, SeverityTag } from "@/components/ui/StatusTags";
import { burn, int, pctOf, timeDhaka, TZ_LABEL } from "@/lib/format";
import type { Overview, SloStatus } from "@/lib/api/types";
import styles from "./overview.module.css";

const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
const STATUS: Record<SloStatus, { label: string; icon: IconName; color: string }> = {
  good: { label: "Healthy", icon: "check", color: "var(--status-good)" },
  warning: { label: "Burning", icon: "clock", color: "var(--status-warning)" },
  serious: { label: "At risk", icon: "alert", color: "var(--status-serious)" },
  critical: { label: "Exhausting", icon: "x", color: "var(--status-critical)" },
};
const CAUSE_LABEL: Record<string, string> = {
  configuration: "Configuration change",
  dependency: "Dependency failure",
  workload: "Workload / traffic",
  abstained: "Abstained (evidence gap)",
};
const LIFECYCLE_COLOR = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)"];

function minutes(v: number | null): string {
  if (v === null) return "—";
  return v >= 60 ? `${Math.floor(v / 60)}h ${Math.round(v % 60)}m` : `${v}`;
}

export function OverviewDashboard({ o }: { o: Overview }) {
  const k = o.kpis;
  const bucketMs = o.bucket_minutes * 60_000;
  const objective = 0.999;
  const sevOrder = ["SEV-1", "SEV-2", "SEV-3", "SEV-4"] as const;
  const errPts = o.series.map((p) => ({ t: p.t, covered: p.covered, values: { err: p.error_rate } as Record<string, number | null> }));
  const peak = o.series.reduce<{ v: number; t: string } | null>((m, p) => (p.error_rate !== null && (!m || p.error_rate > m.v) ? { v: p.error_rate, t: p.t } : m), null);

  return (
    <div className={styles.dash}>
      {/* KPI row: one hero figure, supporting tiles */}
      <div className={styles.kpis}>
        <section className={styles.hero} data-testid="kpi-success" aria-label="Payment success rate">
          <span className={styles.heroLabel}>Payment success rate</span>
          <span className={styles.heroValue}>{pctOf(k.success_rate)}</span>
          <span className={styles.heroFoot}>
            {int(k.requests - k.failures)} of {int(k.requests)} requests succeeded · objective {pctOf(objective)}
          </span>
          <span className={styles.heroFoot}>
            {k.success_rate !== null && k.success_rate < objective ? (
              <span className={styles.statusInline}><Icon name="alert" size={12} style={{ color: "var(--status-critical)" }} /> Below objective by {pctOf(objective - k.success_rate)}</span>
            ) : (
              <span className={styles.statusInline}><Icon name="check" size={12} style={{ color: "var(--status-good)" }} /> Within objective</span>
            )}
            {o.simulated_series ? <span className={styles.sim}>simulated</span> : null}
          </span>
        </section>
        <StatTile
          label="Open incidents"
          value={k.open_incidents}
          testId="kpi-open"
          foot={sevOrder.filter((s) => k.by_severity[s] > 0).map((s) => <span key={s}><SeverityTag severity={s} /> {k.by_severity[s]}</span>)}
        />
        <StatTile label="Waiting on a human" value={k.needs_human} testId="kpi-human" foot={<>{k.escalated} escalated · {k.resolved} resolved</>} />
        <StatTile label="Mean time to acknowledge" value={minutes(k.mtta_min)} unit={k.mtta_min !== null && k.mtta_min < 60 ? "min" : undefined} testId="kpi-mtta" foot={<>n = {k.mtta_n} incidents</>} />
        <StatTile label="Mean time to resolve" value={minutes(k.mttr_min)} unit={k.mttr_min !== null && k.mttr_min < 60 ? "min" : undefined} testId="kpi-mttr" foot={<>n = {k.mttr_n} {k.mttr_n === 1 ? "incident — small sample" : "incidents"}</>} />
        <StatTile label="Agent steps" value={k.agent_steps} testId="kpi-agent" foot={<>{k.agent_rejected} rejected by guards · {compact.format(k.agent_tokens)} tokens</>} />
      </div>

      <div className={styles.row}>
        <ChartCard
          className={styles.wide}
          title="Error rate"
          subtitle={`${o.bucket_minutes}-minute buckets, ${TZ_LABEL}${peak ? ` · peak ${pctOf(peak.v)} at ${timeDhaka(peak.t, false)}` : ""}`}
          simulated={o.simulated_series}
          testId="chart-error-rate"
          table={{
            caption: "Error rate per bucket",
            columns: ["Bucket start", "Requests", "Failures", "Error rate"],
            numeric: [false, true, true, true],
            rows: o.series.map((p) => [timeDhaka(p.t, false), p.covered ? int(p.requests) : "no data", p.covered ? int(p.failures) : "no data", p.covered ? pctOf(p.error_rate) : "no data"]),
          }}
        >
          <TimeSeriesChart
            points={errPts}
            series={[{ key: "err", label: "Error rate", color: "var(--series-1)", area: true }]}
            format={(v) => pctOf(v)}
            threshold={{ value: 1 - objective, label: "SLO 0.1%" }}
            bucketMs={bucketMs}
            ariaLabel={`Error rate over the last ${o.range}`}
            height={260}
          />
        </ChartCard>
        <ChartCard title="Open incidents by state" subtitle="Where each open incident is waiting" testId="chart-lifecycle"
          table={{ caption: "Open incidents by state", columns: ["State", "Incidents"], numeric: [false, true], rows: o.lifecycle.map((l) => [l.label, l.count]) }}>
          <SegmentedBar
            label="Open incidents by state"
            parts={o.lifecycle.map((l, i) => ({ key: l.key, label: l.label, count: l.count, color: LIFECYCLE_COLOR[i]! }))}
          />
          <h3 className={styles.subhead}>Leading cause class</h3>
          <BarList label="Open incidents by leading cause class" rows={o.causes.map((c) => ({ key: c.key, label: CAUSE_LABEL[c.key] ?? c.key, value: c.count }))} testId="chart-causes" />
        </ChartCard>
      </div>

      <div className={styles.row}>
        <ChartCard
          className={styles.wide}
          title="Request volume"
          subtitle={`Requests per ${o.bucket_minutes}-minute bucket${o.service ? ` · ${o.service}` : " · all services"}`}
          simulated={o.simulated_series}
          testId="chart-volume"
          table={{ caption: "Requests per bucket", columns: ["Bucket start", "Requests"], numeric: [false, true], rows: o.series.map((p) => [timeDhaka(p.t, false), p.covered ? int(p.requests) : "no data"]) }}
        >
          <ColumnChart points={o.series.map((p) => ({ t: p.t, value: p.covered ? p.requests : null }))} format={(v) => compact.format(v)} label="Requests" bucketMs={bucketMs} />
        </ChartCard>
        <ChartCard title="Guard outcomes" subtitle="Plans held or refused, by guard" testId="chart-guards"
          table={{ caption: "Guard holds and refusals", columns: ["Guard", "Held or refused"], numeric: [false, true], rows: o.guards.map((g) => [g.name, g.count]) }}>
          <BarList label="Holds and refusals by guard" rows={o.guards.map((g) => ({ key: g.name, label: g.name, value: g.count }))} />
        </ChartCard>
      </div>

      <div className={styles.row}>
        <section className={`${styles.card} ${styles.wide}`} aria-labelledby="slo-h" data-testid="slo-table">
          <header className={styles.cardHead}>
            <div>
              <h2 id="slo-h">Error budget by service</h2>
              <p className={styles.cardSub}>Budget remaining this window and current burn rate. Trend is the error rate across the last 24 buckets.</p>
            </div>
            {o.simulated_series ? <span className={styles.sim}>simulated</span> : null}
          </header>
          <div className="table-wrap">
            <table className={`table ${styles.sloTable}`}>
              <thead>
                <tr>
                  <th scope="col">Service</th>
                  <th scope="col">Status</th>
                  <th scope="col">Budget remaining</th>
                  <th scope="col" className="r">Burn rate</th>
                  <th scope="col">Trend</th>
                </tr>
              </thead>
              <tbody>
                {o.slos.map((s) => {
                  const st = STATUS[s.status];
                  return (
                    <tr key={s.service} data-status={s.status}>
                      <th scope="row">
                        <span className={styles.svc}>{s.service}</span>
                        <span className="xs muted">{s.journey} · {pctOf(s.objective)}</span>
                      </th>
                      <td>
                        <span className={styles.statusInline}><Icon name={st.icon} size={13} style={{ color: st.color }} />{st.label}</span>
                      </td>
                      <td>
                        <div className={styles.meterRow}>
                          <div className={styles.meterTrack} role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(s.budget_remaining * 100)} aria-label={`${s.service} budget remaining`}>
                            <div className={styles.meterFill} style={{ width: `${s.budget_remaining * 100}%`, background: st.color }} />
                          </div>
                          <span className="num">{Math.round(s.budget_remaining * 100)}%</span>
                        </div>
                      </td>
                      <td className="r num">{burn(s.burn_rate)}</td>
                      <td><Sparkline values={s.sparkline} label={`${s.service} error-rate trend, latest ${pctOf(s.sparkline.at(-1))}`} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
        <section className={styles.card} aria-labelledby="queue-h" data-testid="decision-queue">
          <header className={styles.cardHead}>
            <div>
              <h2 id="queue-h">Needs a decision</h2>
              <p className={styles.cardSub}>Highest severity first · {k.needs_human} waiting</p>
            </div>
            <Link href="/incidents" className="btn btn-quiet btn-sm">All incidents <Icon name="arrow" size={12} /></Link>
          </header>
          {o.queue.length === 0 ? (
            <p className="small muted" style={{ padding: "0 16px 16px" }}>Nothing is waiting on a human.</p>
          ) : (
            <ul className={styles.queue}>
              {o.queue.map((q) => (
                <li key={q.id}>
                  <Link href={`/incidents/${q.id}`} className={styles.queueLink}>
                    <span className={styles.queueTop}>
                      <SeverityTag severity={q.severity} />
                      <span className="num xs muted">{q.id}</span>
                      <LifecycleTag lifecycle={q.lifecycle} />
                    </span>
                    <span className={styles.queueTitle}>{q.title}</span>
                    <span className="xs muted">{q.service} · {q.next_decision}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
