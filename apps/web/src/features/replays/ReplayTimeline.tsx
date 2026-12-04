import Link from "next/link";
import { ArrowDownUp, ArrowLeft, ArrowRight, ChevronLeft, ChevronRight, CircleAlert, FileText, History } from "lucide-react";
import type { IncidentProjection } from "@/lib/models";
import { IncidentWorkspace } from "@/features/incidents/IncidentWorkspace";
import { InspectionDialog } from "./InspectionDialog";
import { dhakaTime, scopedHref, type ReplayRun, type ViewMode } from "./model";
import styles from "./Replays.module.css";

interface ReplayTimelineProps {
  run: ReplayRun;
  mode: ViewMode;
  incident?: IncidentProjection | null;
  position?: string;
  evidenceId?: string;
}

export function ReplayTimeline({ run, mode, incident, position, evidenceId }: ReplayTimelineProps) {
  const path = `/replays/${encodeURIComponent(run.id)}`;
  const count = run.events.length;
  const parsed = Number(position);
  const current = position && Number.isSafeInteger(parsed) ? Math.min(count, Math.max(1, parsed)) : count;
  const active = run.events[current - 1];
  const scopedPosition = current === count ? undefined : String(current);
  const timelineHref = scopedHref(path, mode, { position: scopedPosition });
  const record = run.evidence.find((item) => item.id === evidenceId);
  const fullyRevealed = current === count;
  const compareHref = scopedHref("/replays/compare", mode, {
    left: run.id === "m" ? "healthy" : run.id,
    right: run.id === "m" ? run.id : "m",
  });

  return (
    <div className={styles.page}>
      <Link href={scopedHref("/replays", mode)} className={styles.backLink}><ArrowLeft size={15} /> Replays</Link>
      <header className={styles.pageHeader}>
        <div>
          <div className={styles.titleMeta}>
            <span className={styles.mono}>{run.caseId.length === 1 ? `Case ${run.caseId}` : run.caseId}</span>
            <span className={styles.statusPill} data-tone={run.status === "blocked" ? "amber" : "neutral"}>{run.status === "blocked" ? "Blocked" : "Completed historical run"}</span>
          </div>
          <h1 tabIndex={-1}>{run.title}</h1>
          <p>{run.description}</p>
        </div>
        <Link href={compareHref} className={styles.secondaryButton}><ArrowDownUp size={16} /> Compare run</Link>
      </header>

      <dl className={styles.metadata}>
        <div><dt>Source profile</dt><dd>{run.profile}</dd></div>
        <div><dt>Seed</dt><dd className={styles.mono}>{run.seed ?? "Unknown"}</dd></div>
        <div><dt>Evaluation clock</dt><dd>{dhakaTime(run.evaluationTime)}</dd></div>
        <div><dt>Input availability</dt><dd>{run.status === "blocked" ? "Missing source fixture" : "Recorded snapshot"}</dd></div>
      </dl>

      {run.status === "blocked" ? (
        <section className={styles.notice} data-tone="amber" aria-labelledby="input-blocker">
          <CircleAlert size={21} aria-hidden="true" />
          <div><h2 id="input-blocker">Replay input required</h2><p>{run.blocker ?? "The replay service has not published the required input."}</p></div>
        </section>
      ) : (
        <>
          <section className={styles.panel} aria-labelledby="replay-playback">
            <div className={styles.panelHeader}>
              <div><h2 id="replay-playback"><History size={19} aria-hidden="true" /> Recorded playback</h2><p>Read-only incident snapshot.</p></div>
              {count > 0 && <span className={styles.statusPill} data-tone="neutral">Event {current} of {count}</span>}
            </div>
            {active ? (
              <>
                <form action={path} method="get" className={styles.playback}>
                  {mode === "fixture" && <input type="hidden" name="mode" value="fixture" />}
                  <label>Playback position
                    <input type="range" name="position" key={current} min={1} max={count} defaultValue={current} />
                  </label>
                  <button className={styles.secondaryButton}>Go to event</button>
                  <div className={styles.stepButtons}>
                    {current > 1
                      ? <Link className={styles.iconButton} href={scopedHref(path, mode, { position: String(current - 1) })} aria-label="Previous event"><ChevronLeft size={19} /></Link>
                      : <button type="button" className={styles.iconButton} disabled aria-label="Previous event"><ChevronLeft size={19} /></button>}
                    {current < count
                      ? <Link className={styles.iconButton} href={scopedHref(path, mode, { position: String(current + 1) })} aria-label="Next event"><ChevronRight size={19} /></Link>
                      : <button type="button" className={styles.iconButton} disabled aria-label="Next event"><ChevronRight size={19} /></button>}
                  </div>
                </form>
                <div className={styles.currentEvent}>
                  <div>
                    <time dateTime={active.timestamp} className={styles.mono}>{dhakaTime(active.timestamp)}</time>
                    <h3>{active.label}</h3>
                    <p>{active.detail}</p>
                  </div>
                  {active.evidenceId && (
                    <Link href={scopedHref(path, mode, { position: scopedPosition, evidence: active.evidenceId })} scroll={false} prefetch={false} data-modal-trigger={active.evidenceId} className={styles.textLink}>
                      <FileText size={16} /> Inspect evidence
                    </Link>
                  )}
                </div>
                <details className={styles.trajectory}>
                  <summary>Recorded trajectory · {current} {current === 1 ? "event" : "events"}</summary>
                  <ol>
                    {run.events.slice(0, current).map((event, index) => (
                      <li key={event.id}>
                        <time dateTime={event.timestamp} className={styles.mono}>{dhakaTime(event.timestamp)}</time>
                        <div><Link className={styles.textLink} href={scopedHref(path, mode, { position: String(index + 1) })}>{event.label}</Link><p>{event.detail}</p></div>
                      </li>
                    ))}
                  </ol>
                </details>
              </>
            ) : <div className={styles.empty}><p>The stored snapshot has no ordered events.</p></div>}
          </section>
          {!fullyRevealed && (
            <div className={styles.notice} data-tone="neutral">
              <p>The final incident projection becomes available at event {count}.</p>
              <Link className={styles.textLink} href={scopedHref(path, mode)}>Jump to final event <ArrowRight size={15} /></Link>
            </div>
          )}
          {fullyRevealed && incident && <IncidentWorkspace incident={incident} mode={mode} readOnly replayHref={timelineHref} />}
          {fullyRevealed && run.incidentId && !incident && (
            <section className={styles.notice} data-tone="amber"><CircleAlert size={20} /><p>The recorded incident projection is unavailable.</p></section>
          )}
        </>
      )}
      {record && <InspectionDialog record={record} returnTo={timelineHref} />}
      {evidenceId && !record && <div className={styles.notice} data-tone="amber"><p>This evidence record is unavailable in the snapshot.</p><Link className={styles.textLink} href={timelineHref}>Dismiss</Link></div>}
    </div>
  );
}
