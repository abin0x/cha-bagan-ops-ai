import Link from "next/link";
import { ArrowLeft, ArrowRight, CheckCircle2, CircleAlert, FileText, GitMerge } from "lucide-react";
import { InspectionDialog } from "./InspectionDialog";
import { dhakaClock, dhakaTime, scopedHref, type ReplayObservation, type ReplayRun, type ViewMode } from "./model";
import styles from "./Replays.module.css";

const chart = { left: 51, right: 598, top: 12, bottom: 120 };

function percent(value: number | null) {
  return value === null ? "Unknown" : `${value.toLocaleString("en", { maximumFractionDigits: 2 })}%`;
}

function sampleAt(run: ReplayRun, minute: number) {
  return run.observations.find((sample) => sample.minutesAfterSync === minute);
}

function alignedMinutes(left: ReplayRun, right: ReplayRun) {
  const offsets = new Set<number>();
  for (const run of [left, right]) {
    for (const sample of run.observations) {
      if (sample.minutesAfterSync !== null && Number.isFinite(sample.minutesAfterSync)) offsets.add(sample.minutesAfterSync);
    }
    const hold = run.recovery;
    if (hold && hold.sampleIntervalMinutes > 0 && run.observations.length > 0) {
      const windowCount = Math.floor(hold.requiredMinutes / hold.sampleIntervalMinutes);
      for (let window = 1; Number.isSafeInteger(windowCount) && window <= windowCount; window++) {
        offsets.add(window * hold.sampleIntervalMinutes);
      }
    }
  }
  return [...offsets].sort((a, b) => a - b);
}

function retryTrendRuns(run: ReplayRun, minutes: number[]) {
  const runs: { minute: number; rate: number }[][] = [];
  let segment: { minute: number; rate: number }[] = [];
  for (const minute of minutes) {
    const sample = sampleAt(run, minute);
    if (sample?.covered && sample.retryPercent !== null) {
      segment.push({ minute, rate: sample.retryPercent });
    } else if (segment.length > 0) {
      runs.push(segment);
      segment = [];
    }
  }
  if (segment.length > 0) runs.push(segment);
  return runs;
}

function RetryChart({ left, right, minutes }: { left: ReplayRun; right: ReplayRun; minutes: number[] }) {
  const leftRuns = retryTrendRuns(left, minutes);
  const rightRuns = retryTrendRuns(right, minutes);
  const maximum = Math.max(1, ...[...leftRuns, ...rightRuns].flatMap((run) => run.map((point) => point.rate)));
  const ceiling = Math.ceil(maximum / 5) * 5;
  const first = Math.min(0, minutes[0]);
  const last = Math.max(first + 1, minutes[minutes.length - 1]);
  const x = (minute: number) => chart.left + ((minute - first) / (last - first)) * (chart.right - chart.left);
  const y = (rate: number) => chart.bottom - rate / ceiling * (chart.bottom - chart.top);

  return (
    <figure className={styles.chart}>
      <figcaption><h3>Retry rate after sync</h3><p>Sample windows aligned to each controller observation.</p></figcaption>
      <div className={styles.chartScroll}>
        <svg viewBox="0 0 620 156" role="img" aria-label={`Retry rate by minute after sync. Solid line is ${left.title}. Dashed line is ${right.title}. Exact values follow in the table.`}>
          {[0, ceiling / 2, ceiling].map((tick) => (
            <g key={tick}>
              <line className={styles.chartGrid} x1={chart.left} x2={chart.right} y1={y(tick)} y2={y(tick)} />
              <text x={8} y={y(tick) + 4}>{tick}%</text>
            </g>
          ))}
          {[first, ...minutes.filter((minute) => minute > first)].map((minute) => (
            <g key={minute}>
              <line className={styles.chartGrid} x1={x(minute)} x2={x(minute)} y1={chart.top} y2={chart.bottom} />
              <text x={x(minute)} y={143} textAnchor="middle">{minute === 0 ? "Sync" : `${minute > 0 ? "+" : ""}${minute}m`}</text>
            </g>
          ))}
          {[leftRuns, rightRuns].map((segments, side) => (
            <g key={side} className={side === 0 ? styles.chartLeft : styles.chartRight}>
              {segments.map((segment) => (
                <g key={segment[0].minute}>
                  <polyline fill="none" points={segment.map(({ minute, rate }) => `${x(minute)},${y(rate)}`).join(" ")} />
                  {segment.map(({ minute, rate }) => <circle key={minute} cx={x(minute)} cy={y(rate)} r="3" />)}
                </g>
              ))}
            </g>
          ))}
        </svg>
      </div>
      <div className={styles.chartLegend}>
        <span><i className={styles.legendLeft} aria-hidden="true" />{left.title}</span>
        <span><i className={styles.legendRight} aria-hidden="true" />{right.title}</span>
      </div>
    </figure>
  );
}

function SampleCell({ sample, kind }: { sample: ReplayObservation | undefined; kind: "failure" | "retry" }) {
  if (!sample?.covered) return <td className={styles.muted}>Gap</td>;
  const count = kind === "failure" ? sample.failedCount : sample.retryCount;
  const rate = kind === "failure" ? sample.errorPercent : sample.retryPercent;
  return (
    <td className={styles.sampleCell}>
      <strong>{percent(rate)}</strong>
      <small>{count !== null && sample.requestCount !== null
        ? `${count.toLocaleString("en")} / ${sample.requestCount.toLocaleString("en")}`
        : "Counts unavailable"}</small>
    </td>
  );
}

function VerdictCard({ run, mode, evidenceHref }: {
  run: ReplayRun;
  mode: ViewMode;
  evidenceHref: (id: string) => string;
}) {
  const recovery = run.recovery;
  const paymentTone = recovery?.paymentStatus === "healthy" ? "green" : recovery?.paymentStatus === "unhealthy" ? "red" : "neutral";
  const paymentLabel = recovery?.paymentStatus === "healthy" ? "Healthy"
    : recovery?.paymentStatus === "unhealthy" ? "Recovery failed" : "Unknown";
  const sampleEvidence = run.observations.find((sample) => sample.evidenceId)?.evidenceId;
  const syncEvidence = run.events.find((event) => event.evidenceId && event.timestamp === run.applied?.syncedAt)?.evidenceId;

  return (
    <section className={styles.verdictCard}>
      <div className={styles.verdictHeader}>
        <div><span className={styles.subtleLabel}>{run.caseId.length === 1 ? `Case ${run.caseId}` : run.caseId}</span><h2>{run.title}</h2></div>
        <span className={styles.statusPill} data-tone={run.status === "blocked" ? "amber" : "neutral"}>{run.status === "blocked" ? "Blocked" : "Completed historical run"}</span>
      </div>
      <p className={styles.verdictSource}>{run.profile} · {dhakaTime(run.evaluationTime)}</p>
      {run.blocker && <p className={styles.inlineWarning}>{run.blocker}</p>}
      <dl className={styles.verdictRows}>
        <div>
          <dt><GitMerge size={17} aria-hidden="true" /> Intended revision applied</dt>
          <dd>
            <span className={styles.statusPill} data-tone={run.applied ? "green" : "neutral"}>{run.applied ? "Applied" : "Unobserved"}</span>
            {run.applied && <span className={styles.mono} title={dhakaTime(run.applied.syncedAt)}>{run.applied.revision}</span>}
            {syncEvidence && <Link className={styles.textLink} href={evidenceHref(syncEvidence)} scroll={false} prefetch={false} data-modal-trigger={`${run.id}:${syncEvidence}`}>Sync evidence</Link>}
          </dd>
        </div>
        <div>
          <dt><CheckCircle2 size={17} aria-hidden="true" /> Payment journey over the hold</dt>
          <dd><span className={styles.statusPill} data-tone={paymentTone}>{paymentLabel}</span>
            {recovery && `${recovery.coveredHealthyMinutes} of ${recovery.requiredMinutes} healthy minutes`}
          </dd>
        </div>
        <div>
          <dt><CircleAlert size={17} aria-hidden="true" /> Human closure</dt>
          <dd><span className={styles.statusPill} data-tone={recovery?.humanClosure || recovery?.closureEligible ? "green" : recovery ? "amber" : "neutral"}>
            {recovery?.humanClosure ? "Closed" : recovery?.closureEligible ? "Eligible" : recovery ? "Held" : "Unknown"}
          </span>
          {recovery?.humanClosure
            ? `${recovery.humanClosure.actor} · ${dhakaTime(recovery.humanClosure.at)}`
            : recovery && !recovery.closureEligible && recovery.lifecycle !== "RESOLVED" && "Incident open"}</dd>
        </div>
      </dl>
      {recovery && <p className={styles.verdictReason}>{recovery.closureReason}</p>}
      {recovery?.guard && <p className={styles.inlineWarning}>{recovery.guard}</p>}
      <div className={styles.verdictFooter}>
        {sampleEvidence && <Link href={evidenceHref(sampleEvidence)} scroll={false} prefetch={false} data-modal-trigger={`${run.id}:${sampleEvidence}`} className={styles.textLink}><FileText size={15} /> Sample evidence</Link>}
        <Link href={scopedHref(`/replays/${encodeURIComponent(run.id)}`, mode)} className={styles.textLink}>Open run <ArrowRight size={15} /></Link>
      </div>
    </section>
  );
}

export function ReplayCompare({ runs, mode, left, right, evidenceId }: {
  runs: ReplayRun[];
  mode: ViewMode;
  left?: string;
  right?: string;
  evidenceId?: string;
}) {
  const leftId = left ?? runs.find((run) => run.id === "healthy")?.id ?? runs[0]?.id;
  const rightId = right ?? runs.find((run) => run.id === "m")?.id ?? runs[1]?.id;
  const leftRun = runs.find((run) => run.id === leftId);
  const rightRun = runs.find((run) => run.id === rightId);
  const path = "/replays/compare";
  const scope = { left: leftId, right: rightId };
  const returnTo = scopedHref(path, mode, scope);
  const evidence = [leftRun, rightRun].flatMap((run) =>
    run?.evidence.filter((record) => `${run.id}:${record.id}` === evidenceId) ?? [],
  )[0];
  const leftSynced = Boolean(leftRun?.applied && Number.isFinite(Date.parse(leftRun.applied.syncedAt)));
  const rightSynced = Boolean(rightRun?.applied && Number.isFinite(Date.parse(rightRun.applied.syncedAt)));
  const aligned = leftSynced && rightSynced;
  const minutes = aligned && leftRun && rightRun ? alignedMinutes(leftRun, rightRun) : [];

  return (
    <div className={styles.page}>
      <Link href={scopedHref("/replays", mode)} className={styles.backLink}><ArrowLeft size={15} /> Replays</Link>
      <header className={styles.pageHeader}>
        <div><h1 tabIndex={-1}>Recovery comparison</h1><p>Compare controller sync and customer recovery on the same time axis.</p></div>
      </header>
      <form action={path} method="get" className={`${styles.panel} ${styles.compareFilters}`}>
        {mode === "fixture" && <input type="hidden" name="mode" value="fixture" />}
        <label>Left run
          <select name="left" defaultValue={leftId ?? ""}>
            {!leftRun && <option value={leftId ?? ""}>Select a run</option>}
            {runs.map((run) => <option value={run.id} key={run.id}>{run.title} · {run.profile}</option>)}
          </select>
        </label>
        <label>Right run
          <select name="right" defaultValue={rightId ?? ""}>
            {!rightRun && <option value={rightId ?? ""}>Select a run</option>}
            {runs.map((run) => <option value={run.id} key={run.id}>{run.title} · {run.profile}</option>)}
          </select>
        </label>
        <button className={styles.secondaryButton}>Compare selected</button>
      </form>
      {!leftRun || !rightRun ? (
        <div className={styles.notice} data-tone="amber"><CircleAlert size={20} /><div><h2>Run unavailable</h2><p>Choose two runs from the published replay index.</p></div></div>
      ) : (
        <>
          <div className={styles.verdictGrid}>
            {[{ run: leftRun, side: "left" }, { run: rightRun, side: "right" }].map(({ run, side }) => (
              <VerdictCard key={side} run={run} mode={mode} evidenceHref={(id) => scopedHref(path, mode, { ...scope, evidence: `${run.id}:${id}` })} />
            ))}
          </div>
          {!aligned ? (
            <div className={styles.notice} data-tone="amber">
              <CircleAlert size={20} aria-hidden="true" />
              <div><h2>Alignment unavailable</h2>
                <p>{[!leftSynced ? leftRun.title : null, !rightSynced ? rightRun.title : null].filter(Boolean).join(" and ")} {leftSynced || rightSynced ? "has" : "have"} no observed synchronization of the intended revision.</p>
              </div>
            </div>
          ) : (
            <section className={styles.panel} aria-labelledby="aligned-samples">
              <div className={styles.panelHeader}>
                <div><h2 id="aligned-samples">Aligned payment samples</h2>
                  <p>Minute zero is the observed application of each intended revision.</p>
                </div>
                <span className={styles.statusPill} data-tone="green">Controller sync observed</span>
              </div>
              {minutes.length === 0 ? <div className={styles.empty}><p>Neither run published a payment sample after synchronization.</p></div> : (
                <>
                  <RetryChart left={leftRun} right={rightRun} minutes={minutes} />
                  <div className={styles.tableScroll} role="region" aria-label="Scrollable aligned payment samples" tabIndex={0}>
                    <table className={styles.table}>
                      <caption>Counts below each rate use the denominator reported for that payment window.</caption>
                      <thead>
                        <tr>
                          <th scope="col" rowSpan={2}>After sync</th>
                          <th scope="colgroup" colSpan={2}>{leftRun.title}</th>
                          <th scope="colgroup" colSpan={2}>{rightRun.title}</th>
                        </tr>
                        <tr><th scope="col">Failures</th><th scope="col">Retries</th><th scope="col">Failures</th><th scope="col">Retries</th></tr>
                      </thead>
                      <tbody>
                        {minutes.map((minute) => {
                          const leftSample = sampleAt(leftRun, minute);
                          const rightSample = sampleAt(rightRun, minute);
                          const timestamp = leftSample?.timestamp ?? rightSample?.timestamp;
                          return (
                            <tr key={minute}>
                              <th scope="row" className={styles.sampleCell}>
                                <strong>{minute >= 0 ? "+" : ""}{minute} min</strong>
                                <small>{leftSample && rightSample && leftSample.timestamp !== rightSample.timestamp
                                  ? `${dhakaClock(leftSample.timestamp)} / ${dhakaClock(rightSample.timestamp)} BDT`
                                  : timestamp ? `${dhakaClock(timestamp)} BDT` : "Unknown"}</small>
                              </th>
                              <SampleCell sample={leftSample} kind="failure" /><SampleCell sample={leftSample} kind="retry" />
                              <SampleCell sample={rightSample} kind="failure" /><SampleCell sample={rightSample} kind="retry" />
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </section>
          )}
        </>
      )}
      {evidence && <InspectionDialog record={evidence} returnTo={returnTo} triggerKey={evidenceId} />}
      {evidenceId && !evidence && <div className={styles.notice} data-tone="amber"><p>This source record is unavailable in the selected runs.</p><Link className={styles.textLink} href={returnTo}>Dismiss</Link></div>}
    </div>
  );
}
