"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { BarList } from "@/components/charts/BarList";
import { ChartCard } from "@/components/charts/ChartCard";
import { ColumnChart } from "@/components/charts/ColumnChart";
import { SegmentedBar } from "@/components/charts/SegmentedBar";
import { Sparkline } from "@/components/charts/Sparkline";
import { TimeSeriesChart } from "@/components/charts/TimeSeriesChart";
import { Icon, type IconName } from "@/components/ui/Icon";
import { LifecycleTag, SeverityTag } from "@/components/ui/StatusTags";
import { burn, int, pctOf, timeDhaka, TZ_LABEL } from "@/lib/format";
import type { Overview, SloStatus } from "@/lib/api/types";
import { PipelineStrip } from "./PipelineStrip";
import styles from "./overview.module.css";

const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
const STATUS: Record<SloStatus, { label: string; icon: IconName; color: string }> = {
  good: { label: "Healthy", icon: "check", color: "var(--status-good)" },
  warning: { label: "Burning", icon: "clock", color: "var(--status-warning)" },
  serious: { label: "At risk", icon: "alert", color: "var(--status-serious)" },
  critical: { label: "Exhausting", icon: "x", color: "var(--status-critical)" },
};
const CAUSE_LABEL: Record<string, string> = {
  configuration: "Configuration",
  dependency: "Dependency",
  workload: "Workload",
  abstained: "Evidence gap",
};
/** Severity is ordered, so one hue stepped from most to least prominent (tokens.css), not four hues. */
const SEV_COLOR = ["var(--sev-1)", "var(--sev-2)", "var(--sev-3)", "var(--sev-4)"];

function minutes(v: number | null): string {
  if (v === null) return "—";
  return v >= 60 ? `${Math.floor(v / 60)}h ${Math.round(v % 60)}m` : `${v}`;
}

export function OverviewDashboard({ o, detailsOpen, filters, filterable = true }: { o: Overview; detailsOpen: boolean; filters: ReactNode; filterable?: boolean }) {
  const k = o.kpis;
  const bucketMs = o.bucket_minutes * 60_000;
  const sevOrder = ["SEV-1", "SEV-2", "SEV-3", "SEV-4"] as const;
  const errPts = o.series.map((p) => ({ t: p.t, covered: p.covered, values: { err: p.error_rate } as Record<string, number | null> }));
  const firstSev = sevOrder.find((s) => k.by_severity[s] > 0);
  const QUEUE_MAX = 5;
  const BUDGET_MAX = 6;
  // Most at risk first: worst status, then least budget left.
  const RISK: Record<SloStatus, number> = { critical: 0, serious: 1, warning: 2, good: 3 };
  const budgets = [...o.slos].sort((a, b) => RISK[a.status] - RISK[b.status] || a.budget_remaining - b.budget_remaining);
  // Success per covered bucket; buckets with no data are left out of the word-sized trend.
  const successTrend = o.series.flatMap((p) => (p.covered && p.error_rate !== null ? [1 - p.error_rate] : []));

  return (
    <div className={styles.dash}>
      {/* 1. Where things stand: one headline figure and four supporting numbers. */}
      <section className={styles.summary} aria-label="Where things stand">
        <div className={styles.summaryHero} data-testid="kpi-success">
          <span className={styles.statLabel}>Payment success</span>
          <span className={styles.heroValue}>{pctOf(k.success_rate)}</span>
          <span className={styles.heroTrend} data-testid="kpi-success-trend">
            <Sparkline
              values={successTrend}
              width={240}
              height={34}
              color="var(--series-1)"
              label={`Payment success per ${o.bucket_minutes}-minute bucket over the last ${o.range}${o.simulated_series ? ", simulated" : ""}; buckets without data omitted`}
              animate
            />
          </span>
          <span className={styles.statFoot}>
            <span>{int(k.failures)} failed of {int(k.requests)} requests</span>
            {o.simulated_series ? <span className={styles.sim}>simulated</span> : null}
          </span>
        </div>
        <dl className={styles.stats}>
          <div className={styles.stat} data-testid="kpi-open">
            <dt className={styles.statLabel}>Open incidents</dt>
            <dd className={styles.statValue}>{k.open_incidents}</dd>
            <dd className={styles.statFoot}>{firstSev ? <><SeverityTag severity={firstSev} /> {k.by_severity[firstSev]}</> : "none open"}</dd>
          </div>
          <div className={styles.stat} data-testid="kpi-human">
            <dt className={styles.statLabel}>Waiting on a human</dt>
            <dd className={styles.statValue}>{k.needs_human}</dd>
            <dd className={styles.statFoot}>{k.escalated} escalated · {k.resolved} resolved</dd>
          </div>
          <div className={styles.stat} data-testid="kpi-mtta">
            <dt className={styles.statLabel}>Time to acknowledge</dt>
            <dd className={styles.statValue}>{minutes(k.mtta_min)}{k.mtta_min !== null && k.mtta_min < 60 ? <small> min</small> : null}</dd>
            <dd className={styles.statFoot}>mean · n = {k.mtta_n}</dd>
          </div>
          <div className={styles.stat} data-testid="kpi-mttr">
            <dt className={styles.statLabel}>Time to resolve</dt>
            <dd className={styles.statValue}>{minutes(k.mttr_min)}{k.mttr_min !== null && k.mttr_min < 60 ? <small> min</small> : null}</dd>
            <dd className={styles.statFoot}>mean · n = {k.mttr_n}{k.mttr_n === 1 ? " · small sample" : ""}</dd>
          </div>
        </dl>
      </section>

      {/* 2. Where every open incident is in the flow. */}
      <PipelineStrip lifecycle={o.lifecycle} filterable={filterable} />

      {/* 3. What the open incidents are made of, and how much budget each service has left. */}
      <div className={styles.trio} data-testid="breakdown">
        <ChartCard
          title="Open incidents by severity"
          subtitle={`${k.open_incidents} open incidents`}
          testId="chart-severity"
          table={{ caption: "Open incidents by severity", columns: ["Severity", "Incidents"], numeric: [false, true], rows: sevOrder.map((s) => [s, k.by_severity[s]]) }}
        >
          <SegmentedBar label="Open incidents by severity" parts={sevOrder.map((s, i) => ({ key: s, label: s, count: k.by_severity[s], color: SEV_COLOR[i]! }))} />
        </ChartCard>
        <ChartCard
          title="Leading cause"
          subtitle="Class of each leading finding"
          testId="chart-causes"
          table={{ caption: "Open incidents by leading cause class", columns: ["Cause class", "Incidents"], numeric: [false, true], rows: o.causes.map((c) => [CAUSE_LABEL[c.key] ?? c.key, c.count]) }}
        >
          <BarList label="Open incidents by leading cause class" rows={o.causes.map((c) => ({ key: c.key, label: CAUSE_LABEL[c.key] ?? c.key, value: c.count }))} />
        </ChartCard>
        <ChartCard
          title="Error budget left"
          subtitle="Per service, most at risk first"
          simulated={o.simulated_series}
          testId="chart-budget"
          table={{
            caption: "Error budget remaining by service",
            columns: ["Service", "Status", "Budget remaining", "Burn rate"],
            numeric: [false, false, true, true],
            rows: budgets.map((s) => [s.service, STATUS[s.status].label, `${Math.round(s.budget_remaining * 100)}%`, burn(s.burn_rate)]),
          }}
        >
          <ul className={styles.budgetList} aria-label="Error budget remaining by service">
            {budgets.slice(0, BUDGET_MAX).map((s) => {
              const st = STATUS[s.status];
              const pct = Math.round(s.budget_remaining * 100);
              return (
                <li key={s.service} data-status={s.status} title={`${s.service}: ${pct}% left · ${st.label} · burn ${burn(s.burn_rate)}`}>
                  <span className={styles.budgetName}>{s.service}</span>
                  <span className={styles.meterTrack} aria-hidden="true">
                    <span className={styles.meterFill} style={{ width: `${pct}%`, background: st.color }} />
                  </span>
                  <span className={styles.budgetVal}>
                    {pct}%
                    <Icon name={st.icon} size={12} style={{ color: st.color }} aria-label={st.label} />
                  </span>
                </li>
              );
            })}
          </ul>
          {budgets.length > BUDGET_MAX ? <p className="xs muted" style={{ margin: "10px 0 0" }}>{budgets.length - BUDGET_MAX} more in the table view and under Reliability details.</p> : null}
        </ChartCard>
      </div>

      {/* 4. What needs you: the action list. */}
      <section className={styles.queueCard} aria-labelledby="queue-h" data-testid="decision-queue">
        <header className={styles.queueHead}>
          <h2 id="queue-h">Needs a decision</h2>
          <span className={`xs muted ${styles.queueHint}`}>highest severity first</span>
          <span className="spacer" />
          <Link href="/incidents" className="btn btn-quiet btn-sm">
            All {k.needs_human} <Icon name="arrow" size={12} />
          </Link>
        </header>
        {o.queue.length === 0 ? (
          <p className="small muted" style={{ padding: "4px 16px 16px" }}>Nothing is waiting on a human.</p>
        ) : (
          <ul className={styles.queue}>
            {o.queue.slice(0, QUEUE_MAX).map((q) => (
              <li key={q.id}>
                <Link href={`/incidents/${q.id}`} className={styles.queueLink}>
                  <SeverityTag severity={q.severity} />
                  <span className={styles.queueMain}>
                    <span className={styles.queueTitle}>{q.title}</span>
                    <span className="xs muted">
                      <span className="mono">{q.id}</span> · {q.next_decision}
                    </span>
                  </span>
                  <span className={styles.queueState}><LifecycleTag lifecycle={q.lifecycle} /></span>
                  <Icon name="chevronRight" size={14} className={styles.queueChevron} />
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* 5. Everything else, on request. */}
      <details className={styles.more} open={detailsOpen} data-testid="overview-details">
        <summary>
          <Icon name="chevronRight" size={14} className={styles.moreChevron} />
          <span>
            <strong>Reliability details</strong>
            <span className="xs muted">Error rate, request volume, guard outcomes and the full error-budget table</span>
          </span>
        </summary>
        <div className={styles.moreBody}>
          {filters}
          <div className={styles.row}>
            <ChartCard
              className={styles.wide}
              title="Error rate"
              subtitle={`${o.bucket_minutes}-minute buckets, ${TZ_LABEL}`}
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
                bucketMs={bucketMs}
                ariaLabel={`Error rate over the last ${o.range}`}
                height={240}
              />
            </ChartCard>
            <ChartCard
              title="Guard outcomes"
              subtitle={`Plans held or refused, by guard · ${k.agent_steps} agent steps, ${k.agent_rejected} rejected`}
              testId="chart-guards"
              table={{ caption: "Guard holds and refusals", columns: ["Guard", "Held or refused"], numeric: [false, true], rows: o.guards.map((g) => [g.name, g.count]) }}
            >
              <BarList label="Holds and refusals by guard" rows={o.guards.map((g) => ({ key: g.name, label: g.name, value: g.count }))} />
            </ChartCard>
          </div>

          <ChartCard
            title="Request volume"
            subtitle={`Requests per ${o.bucket_minutes}-minute bucket${o.service ? ` · ${o.service}` : " · all services"}`}
            simulated={o.simulated_series}
            testId="chart-volume"
            table={{ caption: "Requests per bucket", columns: ["Bucket start", "Requests"], numeric: [false, true], rows: o.series.map((p) => [timeDhaka(p.t, false), p.covered ? int(p.requests) : "no data"]) }}
          >
            <ColumnChart points={o.series.map((p) => ({ t: p.t, value: p.covered ? p.requests : null }))} format={(v) => compact.format(v)} label="Requests" bucketMs={bucketMs} />
          </ChartCard>

          <section className={styles.card} aria-labelledby="slo-h" data-testid="slo-table">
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
        </div>
      </details>
    </div>
  );
}
