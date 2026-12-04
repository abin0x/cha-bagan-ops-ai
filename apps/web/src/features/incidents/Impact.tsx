'use client';

import { Activity } from 'lucide-react';
import Link from 'next/link';
import { useState } from 'react';
import type { BurnWindow, EvidenceRecord, ImpactProjection, Measurement, TrendSample, VerificationSample } from '@/lib/models';
import { count, interval, rate, time, withQuery } from './display';
import { CardHeader, EvidenceLink, Status } from './WorkspaceParts';
import styles from './IncidentWorkspace.module.css';

const CHART_WIDTH = 550;
const CHART_HEIGHT = 111;
const PLOT_LEFT = 38;
const PLOT_TOP = 7;
const PLOT_RIGHT = 502;
const PLOT_BOTTOM = 87;

function seriesPath(samples: TrendSample[], key: 'errorPercent' | 'retryPercent' | 'latencyMs', x: (at: string) => number, y: (value: number) => number) {
  let previous = false;
  const path: string[] = [];
  for (const sample of samples) {
    const value = sample[key];
    if (value == null) {
      previous = false;
    } else {
      path.push(`${previous ? 'L' : 'M'}${x(sample.at).toFixed(1)},${y(value).toFixed(1)}`);
      previous = true;
    }
  }
  return path.join(' ');
}

function TrendPlot({ impact }: { impact: ImpactProjection }) {
  if (!impact.samples.length) return null;
  const marks = impact.markers.flatMap((mark) => mark.at && Number.isFinite(Date.parse(mark.at)) ? [{ ...mark, at: mark.at }] : []);
  const times = [...impact.samples.map(({ at }) => Date.parse(at)), ...marks.map(({ at }) => Date.parse(at))].filter(Number.isFinite);
  if (!times.length) return null;
  const min = Math.min(...times);
  const max = Math.max(...times);
  const maximum = Math.max(0.1, ...impact.samples.flatMap((sample) => [sample.errorPercent ?? 0, sample.retryPercent ?? 0]));
  const maxLatency = Math.max(1, ...impact.samples.map(({ latencyMs }) => latencyMs ?? 0));
  const x = (at: string) => PLOT_LEFT + (PLOT_RIGHT - PLOT_LEFT) * (Date.parse(at) - min) / Math.max(1, max - min);
  const y = (value: number) => PLOT_BOTTOM - (PLOT_BOTTOM - PLOT_TOP) * value / maximum;
  const latencyY = (value: number) => PLOT_BOTTOM - (PLOT_BOTTOM - PLOT_TOP) * value / maxLatency;
  const hasError = impact.samples.some((sample) => sample.errorPercent != null);
  const hasRetry = impact.samples.some((sample) => sample.retryPercent != null);
  const hasLatency = impact.samples.some((sample) => sample.latencyMs != null);
  const ticks = [0, maximum / 2, maximum];
  if (!hasError && !hasRetry && !hasLatency) return null;

  return <figure className={styles.chart}>
      <svg viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`} role="img" aria-label="Customer errors, retry attempts and latency observations on one time axis. Sample values and event annotations are available below.">
        {ticks.map((tick) => <g key={tick}>{(hasError || hasRetry) && <text x="0" y={y(tick) + 3}>{count(tick, 2)}%</text>}<line x1={PLOT_LEFT} x2={PLOT_RIGHT} y1={y(tick)} y2={y(tick)} />{hasLatency && <text x={PLOT_RIGHT + 4} y={y(tick) + 3}>{count(maxLatency * tick / maximum, 0)} ms</text>}</g>)}
        {marks.map((marker, i) => <g key={`${marker.kind}-${marker.at}-${i}`}><line x1={x(marker.at)} x2={x(marker.at)} y1={PLOT_TOP} y2={PLOT_BOTTOM} strokeDasharray="3 3" /><text x={Math.min(x(marker.at) + 2, PLOT_RIGHT - 38)} y={19 + 11 * (i % 3)}>{marker.kind}</text></g>)}
        {hasError && <path d={seriesPath(impact.samples, 'errorPercent', x, y)} />}
        {hasRetry && <path data-series="retry" d={seriesPath(impact.samples, 'retryPercent', x, y)} />}
        {hasLatency && <path data-series="latency" d={seriesPath(impact.samples, 'latencyMs', x, latencyY)} />}
        {impact.samples.map((sample, index) => <g key={`${sample.at}-${index}`}>
          {sample.errorPercent != null && <circle cx={x(sample.at)} cy={y(sample.errorPercent)} r="2.2" />}
          {sample.retryPercent != null && <circle data-series="retry" cx={x(sample.at)} cy={y(sample.retryPercent)} r="2.2" />}
          {sample.latencyMs != null && <circle data-series="latency" cx={x(sample.at)} cy={latencyY(sample.latencyMs)} r="2.2" />}
        </g>)}
        <text x={PLOT_LEFT} y={103}>{time(new Date(min).toISOString())}</text>
        {max !== min && <text x={PLOT_RIGHT} textAnchor="end" y={103}>{time(new Date(max).toISOString())}</text>}
      </svg>
      <figcaption className={`${styles.caption} ${styles.inline}`}>
        {hasError && <span><b aria-hidden="true">━</b> Payment errors</span>}
        {hasRetry && <span><b aria-hidden="true">┄</b> Retry attempts</span>}
        {hasLatency && <span><b aria-hidden="true">┈</b> Latency</span>}
      </figcaption>
    </figure>;
}

function TrendTable({ impact }: { impact: ImpactProjection }) {
  if (!impact.samples.length) return <p className={styles.caption}>Time-series samples are unavailable.</p>;
  return <>
    <div className={styles.tableWrap}><table className={styles.table}>
      <thead><tr><th scope="col">Observation</th><th scope="col">Payment errors</th><th scope="col">Retries</th><th scope="col">Sample requests</th><th scope="col">Latency</th></tr></thead>
      <tbody>{impact.samples.map((sample: TrendSample & Partial<Pick<VerificationSample, 'requestCount'>>, index) => <tr key={`${sample.at}-${index}`}><th scope="row"><time dateTime={sample.at}>{time(sample.at)}</time></th><td>{sample.errorPercent == null ? 'Gap' : `${count(sample.errorPercent, 4)}%`}</td><td>{sample.retryPercent == null ? 'Gap' : `${count(sample.retryPercent, 4)}%`}</td><td>{count(sample.requestCount)}</td><td>{sample.latencyMs == null ? 'Gap' : `${count(sample.latencyMs)} ms`}</td></tr>)}</tbody>
    </table></div>
    {impact.markers.length > 0 && <ul className={styles.supportList}>{impact.markers.map((marker) => <li key={`${marker.kind}-${marker.label}`}><b>{marker.kind}</b> · <time dateTime={marker.at ?? undefined}>{time(marker.at)}</time> · {marker.label}</li>)}</ul>}
  </>;
}

function burnValue(window: BurnWindow, originalObjective: number, objective: number) {
  if (objective === originalObjective) return window.observed;
  return window.observed == null ? null : window.observed * (100 - originalObjective) / (100 - objective);
}

function MeasureRow({ measure, fallback }: { measure: Measurement | null; fallback: string }) {
  return <tr><th scope="row">{measure?.label ?? fallback}</th><td className={styles.tight}>{measure ? `${count(measure.failed)} / ${count(measure.total)}` : 'Unknown'}</td><td className={styles.tight}>{measure ? rate(measure.failed, measure.total) : 'Unknown'}</td><td>{measure?.note ?? 'Unavailable'}</td></tr>;
}

export function Impact({ impact: observed, href, scope, evidence }: { impact: ImpactProjection; href?: string; scope?: string; evidence: EvidenceRecord[] }) {
  const [objectivePreview, setObjectivePreview] = useState<number | null>(null);
  const impact = {
    ...observed,
    samples: Array.isArray(observed.samples) ? observed.samples.filter((sample) => sample && Number.isFinite(Date.parse(sample.at))) : [],
    markers: Array.isArray(observed.markers) ? observed.markers.filter(Boolean) : [],
  };
  const objective = objectivePreview ?? impact.objective;
  const scoped = scope && [...impact.merchants, ...impact.routes].includes(scope) ? scope : undefined;
  const scopedEvidence = scoped ? evidence.filter((record) => [record.query, record.result].some((text) => text.includes(scoped))) : [];

  return <section className={`${styles.card} ${styles.impact}`} aria-label="Customer impact">
    <CardHeader title="Customer impact" secondary={interval(impact.startAt, impact.endAt)} icon={Activity} />
    <p className={styles.amount}><strong>{count(impact.eligible.failed)}</strong> of {count(impact.eligible.total)} {impact.eligible.label.toLowerCase().includes('stable') ? 'stable payment requests' : 'eligible payment requests'} failed</p>
    <p className={styles.caption}>{impact.journey} · Policy <code>{impact.policyVersion}</code> · {impact.note}</p>
    {impact.merchants.length + impact.routes.length > 0 && <p className={`${styles.caption} ${styles.inline}`}>
      {impact.merchants.map((merchant) => href ? <Link key={merchant} className={styles.textLink} href={withQuery(href, 'scope', merchant)} prefetch={false} scroll={false} aria-current={merchant === scoped ? 'true' : undefined}>Merchant {merchant}</Link> : <Status key={merchant}>Merchant {merchant}</Status>)}
      {impact.routes.map((route) => href ? <Link key={route} className={styles.textLink} href={withQuery(href, 'scope', route)} prefetch={false} scroll={false} aria-current={route === scoped ? 'true' : undefined}>{route}</Link> : <Status key={route}>{route}</Status>)}
    </p>}
    {href && scoped && <p className={`${styles.caption} ${styles.inline}`}><b>Evidence for {scoped}</b>{scopedEvidence.length ? scopedEvidence.map((record) => <EvidenceLink key={record.id} id={record.id} evidence={evidence} href={href} />) : 'No separate evidence in this projection.'}<Link className={styles.textLink} href={withQuery(href, 'scope')} prefetch={false} scroll={false}>Clear scope</Link></p>}
    <div className={styles.tableWrap}>
      <table className={styles.table}>
        <thead><tr><th scope="col">Traffic cohort</th><th scope="col">Failed / total</th><th scope="col">Rate</th><th scope="col">Window scope</th></tr></thead>
        <tbody>
          <MeasureRow measure={impact.raw} fallback="Raw edge" />
          <MeasureRow measure={impact.eligible} fallback="Stable eligible" />
          <MeasureRow measure={impact.canary} fallback="Canary traffic" />
          <MeasureRow measure={impact.shed} fallback="Locally shed traffic" />
          {impact.logical && <MeasureRow measure={impact.logical} fallback="Logical requests" />}
          {impact.attempts && <MeasureRow measure={impact.attempts} fallback="Retry attempts" />}
        </tbody>
      </table>
    </div>
    {impact.fleetLoad != null && <p className={styles.caption}>Fleet load <b>{count(impact.fleetLoad)}×</b></p>}
    <details className={styles.details}>
      <summary>Eligibility, exclusions and identity coverage</summary>
      {impact.exclusions.length ? <div className={styles.tableWrap}><table className={styles.table}>
        <thead><tr><th scope="col">Exclusion</th><th scope="col">Requests / failures</th><th scope="col">Without this exclusion</th></tr></thead>
        <tbody>{impact.exclusions.map((exclusion) => {
          const denominator = impact.eligible.total + exclusion.count;
          const failures = impact.eligible.failed + exclusion.failures;
          return <tr key={exclusion.label}><th scope="row">{exclusion.label}<p className={styles.caption}>{exclusion.reason}</p></th><td>{count(exclusion.count)} / {count(exclusion.failures)}</td><td>{count(failures)} / {count(denominator)} · {rate(failures, denominator)}</td></tr>;
        })}</tbody>
      </table></div> : <p className={styles.caption}>No exclusions are recorded for this window.</p>}
      <p className={styles.caption}>Distinct users {count(impact.distinctUsers)} · {impact.identityCoverage}</p>
    </details>
    <div className={styles.desktopPlot}><TrendPlot impact={impact} /></div>
    <details className={styles.details}>
      <summary>Trend samples and observation timeline</summary>
      <div className={styles.mobilePlot}><TrendPlot impact={impact} /></div><TrendTable impact={impact} />
    </details>
    <details className={styles.details}>
      <summary>Burn tiers and error budget</summary>
      <p className={styles.caption}>Remaining budget {impact.budget.remaining == null ? 'Unknown' : `${count(impact.budget.remaining)}%`} · {impact.budget.history}</p>
      <label className={`${styles.caption} ${styles.inline}`}>Read-only objective preview <select className={styles.select} value={objectivePreview ?? ''} onChange={(event) => setObjectivePreview(event.target.value ? Number(event.target.value) : null)}><option value="">Configured {impact.objective}%</option><option value="99.9">99.9%</option><option value="99">99%</option></select></label>
      <div className={styles.tableWrap}><table className={styles.table}>
        <thead><tr><th scope="col">Threshold</th><th scope="col">Long window</th><th scope="col">Short window</th><th scope="col">Recorded disposition</th></tr></thead>
        <tbody>{impact.burn.map((tier) => <tr key={tier.threshold}>
          <th scope="row">{tier.threshold}×</th>
          {[tier.long, tier.short].map((window) => {
            const value = burnValue(window, impact.objective, objective);
            return <td key={window.label}><b>{window.label} · {value == null ? 'Unknown' : `${count(value)}×`}</b><br /><span className={styles.muted}>{count(window.failures)} / {count(window.total)} · {window.covered}/{window.expected} covered</span></td>;
          })}
          <td><Status tone={tier.disposition === 'Firing' ? 'red' : tier.disposition === 'Clear' ? 'green' : 'neutral'}>{tier.disposition}</Status></td>
        </tr>)}</tbody>
      </table></div>
    </details>
  </section>;
}
