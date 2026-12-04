import Link from "next/link";
import { Activity, AlertTriangle, ArrowRight, Database, GitMerge, HeartPulse, ListOrdered, Radio, Server, Timer } from "lucide-react";
import { InspectionDialog } from "@/features/replays/InspectionDialog";
import { dhakaTime, scopedHref } from "@/features/replays/model";
import { ConnectionRefresh } from "./ConnectionRefresh";
import type { HealthStatus, PlatformHealthProjection, ViewMode } from "./model";
import styles from "./PlatformHealth.module.css";

function healthTone(status: HealthStatus) {
  if (status === "Ready" || status === "Healthy") return "green";
  if (status === "Degraded") return "amber";
  if (status === "Unavailable") return "red";
  return "neutral";
}

function seconds(value: number | null) {
  return value === null ? "Unknown" : `${value.toLocaleString("en")} s`;
}

export function PlatformHealth({ health, mode, checkId }: { health: PlatformHealthProjection; mode: ViewMode; checkId?: string }) {
  const path = "/platform-health";
  const href = (id?: string) => scopedHref(path, mode, { check: id });
  const current = [...health.checks, ...health.alerts].find((item) => item.id === checkId);
  const ai = health.checks.find((check) => check.id === "llm");
  const firing = health.alerts.filter((alert) => alert.state === "Firing").length;
  const metrics = [
    { label: "Commander readiness", value: health.commander, note: "Operator control plane", icon: Server, tone: healthTone(health.commander) },
    { label: "Worker queue", value: health.queueDepth === null ? "Unknown" : `${health.queueDepth.toLocaleString("en")} queued`, note: `${health.worker} · oldest ${seconds(health.oldestQueuedSeconds)}`, icon: ListOrdered, tone: health.worker === "Running" ? "green" : health.worker === "Unknown" ? "neutral" : "amber" },
    { label: "Telemetry age", value: seconds(health.telemetryAgeSeconds), note: `Observed ${dhakaTime(health.lastObservationAt)}`, icon: Radio, tone: health.stale ? "amber" : "neutral" },
    { label: "Firing alerts", value: health.alerts.length ? String(firing) : "Unknown", note: health.alerts.length ? `${health.alerts.length} published alert rules` : "No alert projection published", icon: Activity, tone: firing ? "red" : "neutral" },
  ];

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <div><h1 tabIndex={-1}>Platform health</h1><p>Commander readiness, telemetry and delivery dependencies.</p></div>
        {mode === "live" && <ConnectionRefresh />}
      </header>
      <p className={styles.sourceLine}><span className={styles.pill} data-tone={health.stale ? "amber" : "neutral"}>{health.stale ? "Stale projection" : health.source}</span><span>Observed {dhakaTime(health.observedAt)}</span><span className={styles.mono}>Sequence {health.sequence}</span></p>
      <section className={styles.metrics} aria-label="Platform overview">
        {metrics.map(({ label, value, note, icon: Icon, tone }) => (
          <article className={styles.metric} data-tone={tone} key={label}>
            <h2><Icon size={16} aria-hidden="true" /> {label}</h2>
            <strong>{value}</strong>
            <p>{note}</p>
          </article>
        ))}
      </section>
      {ai?.status === "Unavailable" && (
        <div className={styles.degraded} role="status">
          <AlertTriangle size={21} aria-hidden="true" />
          <div><h2>AI model unavailable</h2><p>{ai.detail}</p></div>
          {ai.evidence && <Link href={href(ai.id)} scroll={false} prefetch={false} data-modal-trigger={ai.id} className={styles.link}>Inspect check <ArrowRight size={16} /></Link>}
        </div>
      )}
      <section className={styles.panel} aria-labelledby="dependency-checks">
        <div className={styles.panelHeader}><div><h2 id="dependency-checks"><Database size={18} aria-hidden="true" /> Dependency checks</h2><p>Latest readings and the last observed successful check.</p></div></div>
        {health.checks.length > 0 ? (
          <div className={styles.tableScroll} role="region" aria-label="Scrollable dependency checks" tabIndex={0}>
            <table className={styles.table}>
              <thead><tr><th scope="col">Dependency</th><th scope="col">State</th><th scope="col">Observed</th><th scope="col">Last success</th></tr></thead>
              <tbody>
                {health.checks.map((check) => (
                  <tr key={check.id}>
                    <th scope="row">
                      {check.evidence
                        ? <Link href={href(check.id)} scroll={false} prefetch={false} data-modal-trigger={check.id} className={styles.link} aria-label={`Inspect ${check.dependency} evidence`}>{check.dependency} <ArrowRight size={14} /></Link>
                        : check.dependency}
                      <small>{check.evidence ? check.group : `${check.group} · ${check.detail}`}</small>
                    </th>
                    <td><span className={styles.pill} data-tone={healthTone(check.status)}>{check.status}</span></td>
                    <td className={styles.mono}>{dhakaTime(check.observedAt)}</td>
                    <td className={styles.mono}>{dhakaTime(check.lastSuccessAt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className={styles.empty}>No dependency checks were published for this observation.</p>}
        <dl className={styles.operations}>
          <div><dt><HeartPulse size={16} aria-hidden="true" /> Worker heartbeat</dt><dd>{dhakaTime(health.heartbeatAt)}</dd></div>
          <div><dt><Timer size={16} aria-hidden="true" /> Last successful observation</dt><dd>{dhakaTime(health.lastObservationAt)}</dd></div>
          <div><dt><GitMerge size={16} aria-hidden="true" /> Git adapter mode</dt><dd>{health.adapterMode}</dd></div>
          <div><dt>Last controller sync</dt><dd>{dhakaTime(health.lastSyncAt)}</dd></div>
        </dl>
      </section>
      <section className={styles.panel} aria-labelledby="alert-transitions">
        <div className={styles.panelHeader}><div><h2 id="alert-transitions"><Activity size={18} aria-hidden="true" /> Alert transitions</h2><p>Recorded firing and clearing times for each published rule.</p></div></div>
        {health.alerts.length > 0 ? (
          <div className={styles.tableScroll} role="region" aria-label="Scrollable alert transitions" tabIndex={0}>
            <table className={styles.table}>
              <thead><tr><th scope="col">Alert rule</th><th scope="col">State</th><th scope="col">Fired</th><th scope="col">Cleared</th></tr></thead>
              <tbody>
                {health.alerts.map((alert) => (
                  <tr key={alert.id}>
                    <th scope="row">
                      {alert.evidence
                        ? <Link className={styles.link} href={href(alert.id)} scroll={false} prefetch={false} data-modal-trigger={alert.id} aria-label={`Inspect ${alert.name} evidence`}>{alert.name} <ArrowRight size={14} /></Link>
                        : alert.name}
                      <small>{alert.rule}</small>
                    </th>
                    <td><span className={styles.pill} data-tone={alert.state === "Firing" ? "red" : alert.state === "Unknown" ? "neutral" : "green"}>{alert.state}</span></td>
                    <td className={styles.mono}>{dhakaTime(alert.firedAt)}</td>
                    <td className={styles.mono}>{dhakaTime(alert.clearedAt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className={styles.empty}>No alert data was published for this observation.</p>}
      </section>
      {current?.evidence && <InspectionDialog record={current.evidence} returnTo={href()} triggerKey={current.id} />}
      {checkId && !current?.evidence && <div className={styles.degraded}><p>Evidence for this check is unavailable.</p><Link href={href()} className={styles.link}>Dismiss</Link></div>}
    </div>
  );
}
