'use client';

import { FileSearch, History, ScanEye, ShieldCheck, X } from 'lucide-react';
import { useId } from 'react';
import { Modal } from '@/components/Modal';
import { formatClock } from '@/lib/format';
import type { EvidenceRecord, FindingCandidate, IncidentProjection, VerificationProjection } from '@/lib/models';
import { count, interval, time } from './display';
import { CardHeader, Diff, EvidenceLink, Notice, Status } from './WorkspaceParts';
import styles from './IncidentWorkspace.module.css';

export function EvidenceDrawer({ id, record, onClose }: { id: string; record?: EvidenceRecord; onClose: () => void }) {
  const headingId = useId();

  const sourceUrl = record?.sourceUrl;
  const safeSource = sourceUrl && /^https?:\/\//i.test(sourceUrl) && !record?.untrusted ? sourceUrl : undefined;

  return <Modal className={`${styles.dialog} ${styles.drawer}`} labelledBy={headingId} onDismiss={onClose} returnFocusKey={id}>
    <div className={styles.dialogContent}>
      <header className={styles.dialogHeader}>
        <div><span className={styles.identity}>{id} · Evidence record</span><h2 id={headingId}>{record?.title ?? 'Evidence unavailable'}</h2></div>
        <button className={styles.iconButton} type="button" aria-label="Close evidence" onClick={onClose}><X size={18} aria-hidden="true" /></button>
      </header>
      {record ? <>
        {record.untrusted && <Notice tone="amber"><b>Untrusted source text.</b> This record is shown for inspection. Use the independent evidence in the incident to verify the finding.</Notice>}
        <dl className={styles.metadata}>
          <dt>Type</dt><dd>{record.type}</dd>
          <dt>Service</dt><dd>{record.service}</dd>
          <dt>Reporter</dt><dd>{record.reporter}</dd>
          <dt>Time range</dt><dd>{interval(record.startAt, record.endAt)}</dd>
          <dt>Recorded</dt><dd><time dateTime={record.recordedAt}>{time(record.recordedAt, true)}</time></dd>
        </dl>
        <h3>Original query</h3><pre className={styles.record}>{record.query || 'Unavailable'}</pre>
        <h3>Stored result</h3><pre className={styles.record}>{record.result || 'Unavailable'}</pre>
        <h3>Coverage and gaps</h3><p className={styles.caption}>{record.gaps || 'Unknown'}</p>
        {safeSource && <a className={styles.textLink} href={safeSource} target="_blank" rel="noreferrer">Open original source</a>}
      </> : <p className={styles.caption}>This evidence ID is unavailable in the incident’s recorded scope.</p>}
    </div>
  </Modal>;
}

function Candidate({ candidate, label, evidence, href }: { candidate: FindingCandidate; label: string; evidence: EvidenceRecord[]; href: string }) {
  return <div className={styles.candidate}>
    <span className={styles.candidateTag}>{label} · {candidate.kind} · {candidate.confidence}</span>
    <h3>{candidate.title}</h3><p className={styles.caption}>{candidate.explanation}</p>
    <dl className={styles.metadata}>
      <dt>Supporting evidence</dt><dd className={styles.inline}>{candidate.forEvidence.length ? candidate.forEvidence.map((id) => <EvidenceLink key={id} id={id} evidence={evidence} href={href} />) : 'No supporting record available'}</dd>
      <dt>Contrary evidence</dt><dd className={styles.inline}>{candidate.againstEvidence.length ? candidate.againstEvidence.map((id) => <EvidenceLink key={id} id={id} evidence={evidence} href={href} />) : 'No contrary record available'}</dd>
    </dl>
  </div>;
}

export function Findings({ incident, href }: { incident: IncidentProjection; href: string }) {
  const { findings, evidence } = incident;
  const { configuration, decision } = findings;
  const untrusted = evidence.filter((record) => record.untrusted);
  return <section id="incident-diagnosis" className={`${styles.card} ${styles.findings}`} aria-label="Diagnosis and evidence">
    <CardHeader title="Diagnosis and evidence" icon={ScanEye} />
    {decision && <Notice tone="green"><b>Operator {decision.kind.toLowerCase()} · {decision.actor}</b><p>{decision.title}{decision.causeKind && ` · ${decision.causeKind}`} · <time dateTime={decision.at}>{time(decision.at)}</time></p><p>{decision.rationale}</p></Notice>}
    <Candidate candidate={findings.leading} label="AI leading cause" evidence={evidence} href={href} />
    <Candidate candidate={findings.alternative} label="Strongest alternative" evidence={evidence} href={href} />
    <div className={styles.question}><Notice><b>Next observation</b><p>{findings.question}</p></Notice></div>
    {untrusted.length > 0 && <Notice tone="amber"><b>{untrusted.length} untrusted source records</b><p className={styles.inline}>{untrusted.map((record) => <EvidenceLink key={record.id} id={record.id} evidence={evidence} href={href} />)}</p></Notice>}
    {configuration && <details className={styles.details}>
      <summary>Configuration object and source diff</summary>
      <dl className={styles.metadata}>
        <dt>Object</dt><dd><code>{configuration.object}</code></dd>
        <dt>Actor</dt><dd>{configuration.actor ?? 'Unknown'}</dd>
        <dt>Applied revision</dt><dd><code>{configuration.appliedRevision ?? 'Unknown'}</code></dd>
        <dt>Source diff</dt><dd><EvidenceLink id={configuration.sourceEvidenceId} evidence={evidence} href={href} /></dd>
      </dl>
      <Diff fields={configuration.fields} />
      <ul className={styles.supportList}>{configuration.markers.map((marker) => <li key={`${marker.kind}-${marker.label}`}><b>{marker.kind}</b> · <time dateTime={marker.at ?? undefined}>{time(marker.at)}</time> · {marker.label}</li>)}</ul>
    </details>}
    {evidence.length > 0 && <details className={styles.details}>
      <summary>All scoped evidence ({evidence.length})</summary>
      <table className={styles.table}><thead><tr><th scope="col">Stored evidence</th><th scope="col">Service</th><th scope="col">Recorded</th></tr></thead><tbody>
        {evidence.map((record) => <tr key={record.id}><th scope="row"><EvidenceLink id={record.id} evidence={evidence} href={href} /></th><td>{record.service}</td><td><time dateTime={record.recordedAt}>{time(record.recordedAt)}</time></td></tr>)}
      </tbody></table>
    </details>}
  </section>;
}

export function Verification({ verification, href, evidence }: { verification: VerificationProjection; href: string; evidence: EvidenceRecord[] }) {
  const applied = Boolean(verification.expectedRevision && verification.appliedRevision === verification.expectedRevision && verification.syncedAt);
  const healthy = verification.symptom === 'Healthy';
  const waiting = verification.symptom === 'Awaiting samples';
  const required = verification.sampleIntervalMinutes > 0 ? Math.ceil(verification.holdMinutes / verification.sampleIntervalMinutes) : null;
  return <section id="incident-verification" className={`${styles.card} ${styles.verification}`} aria-label="Recovery verification">
    <CardHeader title="Recovery verification" icon={ShieldCheck} secondary={`${count(verification.holdMinutes)} min hold`} />
    <div className={styles.verdict}>
      <div className={styles.verdictRow}><b>Intended revision applied</b><Status tone={applied ? 'green' : 'neutral'}>{applied ? 'Applied' : 'Awaiting confirmation'}</Status><p>Expected <code>{verification.expectedRevision ?? 'Unknown'}</code> · Observed <code>{verification.appliedRevision ?? 'Unknown'}</code> · Sync {time(verification.syncedAt)}</p></div>
      <div className={styles.verdictRow}><b>Payment journey healthy over the hold</b><Status tone={healthy ? 'green' : waiting ? 'amber' : 'red'}>{verification.symptom}</Status><p>{verification.observed} · Target {verification.target} · {count(verification.consecutiveHealthy)}/{count(required)} consecutive healthy intervals · {count(verification.availableSamples)} covered · {count(verification.sampleIntervalMinutes)} min per interval</p></div>
      <div className={styles.verdictRow}><b>Human closure</b><Status tone={verification.closedBy || verification.closureEligible ? 'green' : 'amber'}>{verification.closedBy ? 'Closed' : verification.closureEligible ? 'Eligible' : 'Held'}</Status><p>{verification.closedBy ? `${verification.closedBy} · ${time(verification.closedAt)}` : verification.closureReason}</p></div>
    </div>
    {verification.samples.length > 0 && <ol className={styles.holdStrip} aria-label="Hold coverage by sample time">
      {verification.samples.map((sample, index) => <li key={`${sample.at}-${index}`} data-tone={!sample.covered ? 'neutral' : sample.healthy ? 'green' : 'red'}>
        <time dateTime={sample.at}>{formatClock(sample.at)} BDT</time><b>{sample.covered ? sample.healthy ? 'Healthy' : 'Unhealthy' : 'Gap'}</b>
        {sample.evidenceId && <EvidenceLink id={sample.evidenceId} evidence={evidence} href={href} concise />}
      </li>)}
    </ol>}
    <p className={styles.caption}>{verification.gapReason && `${verification.gapReason} · `}Budget consumed {verification.budgetConsumed == null ? 'Unknown' : `${count(verification.budgetConsumed)}%`}{verification.budgetBasis && ` · ${verification.budgetBasis}`}</p>
    {verification.samples.length > 0 && <details className={styles.details}>
      <summary>Observed hold samples</summary>
      <table className={styles.table}><thead><tr><th scope="col">Observed at</th><th scope="col">Coverage</th><th scope="col">Customer signal</th></tr></thead><tbody>
        {verification.samples.map((sample, index) => <tr key={`${sample.at}-${index}`}><th scope="row"><time dateTime={sample.at}>{time(sample.at)}</time></th><td>{sample.covered ? 'Covered' : 'Missing'}</td><td>{sample.observed}</td></tr>)}
      </tbody></table>
    </details>}
  </section>;
}

export function IncidentHistory({ incident, href }: { incident: IncidentProjection; href: string }) {
  return <div className={styles.history}>
    <section className={styles.card} aria-label="Durable incident history">
      <CardHeader title="Incident history" secondary={`Event ${incident.sequence}`} icon={History} />
      {incident.correctionReuse && <Notice tone="green"><b>Later decision changed by the correction</b><p>{incident.correctionReuse}</p></Notice>}
      {incident.events.length ? <ol className={styles.eventList}>
        {[...incident.events].sort((a, b) => b.sequence - a.sequence).map((event) => <li key={event.id}>
          <b>{event.title}</b><Status tone={event.kind === 'Refusal' || event.kind === 'Escalation' ? 'amber' : event.kind === 'Effect' ? 'green' : 'neutral'}>{event.kind}</Status>
          <p className={styles.muted}><time className={styles.mono} dateTime={event.at}>{time(event.at, true)}</time> · {event.actor}{event.revision != null && ` · Revision ${event.revision}`}{event.guard && ` · Guard ${event.guard}`}{event.effectId && <> · Effect <code>{event.effectId}</code></>}</p>
          <p>{event.rationale}</p>{event.evidenceIds.length > 0 && <p className={styles.inline}>{event.evidenceIds.map((id) => <EvidenceLink key={id} id={id} evidence={incident.evidence} href={href} />)}</p>}
        </li>)}
      </ol> : <p className={styles.caption}>No durable events were returned in this scope.</p>}
    </section>
    <section className={styles.card} aria-label="Recorded agent activity and evaluation">
      <CardHeader title="Agent activity and evaluation" icon={FileSearch} />
      <details className={styles.details}><summary>Agent trajectory ({incident.trajectory.length})</summary>
        {incident.trajectory.map((entry) => <div className={styles.candidate} key={entry.id}>
          <h3>{entry.tool}</h3><p className={styles.caption}>{time(entry.at)} · {entry.durationMs == null ? 'Unknown duration' : `${count(entry.durationMs)} ms`} · {count(entry.tokens)} tokens</p>
          <dl className={styles.metadata}><dt>Input digest</dt><dd><code>{entry.inputDigest}</code></dd><dt>Redacted arguments</dt><dd><code>{entry.arguments}</code></dd><dt>Result</dt><dd>{entry.result}</dd><dt>Recorded decision</dt><dd>{entry.decision}</dd><dt>Stop reason</dt><dd>{entry.stopReason ?? 'Unavailable'}</dd><dt>Evidence</dt><dd className={styles.inline}>{entry.evidenceIds.map((id) => <EvidenceLink key={id} id={id} evidence={incident.evidence} href={href} />)}</dd></dl>
        </div>)}
        {!incident.trajectory.length && <p className={styles.caption}>No trajectory was recorded.</p>}
      </details>
      <details className={styles.details}><summary>Evaluation measures ({incident.evaluation.length})</summary>
        {incident.evaluation.length ? <table className={styles.table}><thead><tr><th scope="col">Measure</th><th scope="col">Observed</th><th scope="col">Samples</th><th scope="col">Coverage</th><th scope="col">Denominator</th></tr></thead><tbody>
          {incident.evaluation.map((item) => <tr key={item.label}><th scope="row">{item.label}</th><td>{item.observed}</td><td>{count(item.samples)}</td><td>{item.coverage}</td><td>{count(item.denominator)}</td></tr>)}
        </tbody></table> : <p className={styles.caption}>No evaluation measures were returned.</p>}
      </details>
    </section>
  </div>;
}
