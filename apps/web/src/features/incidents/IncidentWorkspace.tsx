'use client';

import { ArrowLeft, RefreshCw } from 'lucide-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';
import { pollIncident } from '@/lib/api/browser';
import type { IncidentProjection } from '@/lib/models';
import { Decision } from './Decision';
import { humanize, sourceLabel, time, withQuery } from './display';
import { Impact } from './Impact';
import { EvidenceDrawer, Findings, IncidentHistory, Verification } from './Investigation';
import { Notice, Status } from './WorkspaceParts';
import styles from './IncidentWorkspace.module.css';

interface WorkspaceProps {
  incident: IncidentProjection;
  mode: 'live' | 'fixture';
  evidenceId?: string;
  readOnly?: boolean;
  replayHref?: string;
  scope?: string;
}

const refreshMs = 5_000;
const requestTimeoutMs = 8_000;

export function IncidentWorkspace(props: WorkspaceProps) {
  return <Workspace key={`${props.mode}:${props.incident.id}:${Boolean(props.readOnly)}:${props.incident.permissions.actor}:${props.incident.permissions.role}`} {...props} />;
}

function Workspace({ incident: serverIncident, mode, evidenceId, readOnly = false, replayHref, scope }: WorkspaceProps) {
  const router = useRouter();
  const [latest, setLatest] = useState<IncidentProjection | null>(null);
  const [connectionIssue, setConnectionIssue] = useState('');
  const activeRequest = useRef<AbortController | null>(null);
  const incident = latest && latest.sequence >= serverIncident.sequence ? latest : serverIncident;
  const historical = readOnly || mode === 'fixture';
  const active = !historical && incident.lifecycle !== 'RESOLVED';
  const id = incident.id;
  const suffix = mode === 'fixture' ? '?mode=fixture' : '';
  const href = replayHref ?? withQuery(`/incidents/${encodeURIComponent(id)}${suffix}`, 'scope', scope);

  const refresh = useCallback(async () => {
    if (historical) return;
    activeRequest.current?.abort();
    const request = new AbortController();
    activeRequest.current = request;
    const deadline = window.setTimeout(() => request.abort('timed-out'), requestTimeoutMs);
    try {
      const result = await pollIncident(id, request.signal);
      if (activeRequest.current !== request) return;
      if (request.signal.aborted) {
        if (request.signal.reason === 'timed-out') setConnectionIssue('The API read timed out.');
        return;
      }
      if (!result.ok) {
        setConnectionIssue(result.status === 401 ? 'The operator session expired.' : result.status === 403 ? 'This scope is no longer available to the operator.' : result.message);
        return;
      }
      if (result.data.id !== id) {
        setConnectionIssue('The API returned a different incident.');
        return;
      }
      setLatest((previous) => !previous || result.data.sequence >= previous.sequence ? result.data : previous);
      setConnectionIssue('');
    } finally {
      window.clearTimeout(deadline);
      if (activeRequest.current === request) activeRequest.current = null;
    }
  }, [historical, id]);

  useEffect(() => {
    if (!active) return;
    let timer: number | undefined;
    let disposed = false;
    const schedule = () => {
      if (!disposed && document.visibilityState === 'visible' && timer === undefined) {
        timer = window.setTimeout(async () => {
          timer = undefined;
          await refresh();
          schedule();
        }, refreshMs);
      }
    };
    const stop = () => {
      window.clearTimeout(timer);
      timer = undefined;
      activeRequest.current?.abort();
    };
    const onVisibility = () => {
      stop();
      if (document.visibilityState === 'visible') void refresh().then(schedule);
    };
    schedule();
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      disposed = true;
      stop();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [active, refresh]);

  return <div className={styles.workspace}>
    {!replayHref && <Link className={styles.back} href={`/incidents${suffix}`}><ArrowLeft size={15} aria-hidden="true" />Incident queue</Link>}
    <header className={styles.header}>
      <div>
        <div className={styles.headingLine}><span className={styles.identity}>{incident.id}</span><Status>{sourceLabel(incident.source.mode)}</Status></div>
        <h1 tabIndex={-1}>{incident.title}</h1>
        <p>{incident.journey} · {incident.scope}</p>
      </div>
      <dl className={styles.headerMeta}>
        <div><dt>Owner</dt><dd>{incident.owner}</dd></div>
        <div><dt>Environment</dt><dd>{incident.environment}</dd></div>
        <div><dt>Last observation</dt><dd><time className={styles.mono} dateTime={incident.observedAt}>{time(incident.observedAt)}</time></dd></div>
        <div><dt>Source profile</dt><dd>{incident.source.profile}</dd></div>
      </dl>
    </header>
    <dl className={styles.stateRow}>
      <div><dt>Impact severity</dt><dd><Status tone={incident.severity === 'SEV-1' ? 'red' : incident.severity === 'SEV-2' ? 'amber' : 'neutral'}>{incident.severity}</Status></dd></div>
      <div><dt>Lifecycle</dt><dd><Status tone={incident.lifecycle === 'RESOLVED' ? 'green' : incident.lifecycle === 'ESCALATED' || incident.held ? 'amber' : 'neutral'}>{humanize(incident.lifecycle)}</Status></dd></div>
      <div><dt>Attribution</dt><dd><Status tone={incident.findings.decision ? 'green' : 'neutral'}>{incident.attribution}</Status></dd></div>
    </dl>
    <a className={styles.mobileDecisionLink} href="#incident-decision">Jump to current decision</a>
    {connectionIssue && <Notice tone="amber" announce>
      <b>Stale projection · event {incident.sequence}</b><p>{connectionIssue} Showing the last confirmed observation.</p>
      <button className={styles.button} type="button" onClick={() => { void refresh(); }}><RefreshCw size={12} aria-hidden="true" />Refresh observation</button>
    </Notice>}
    <div className={styles.layout}>
      <Impact impact={incident.impact} href={replayHref ? undefined : href} scope={scope} evidence={incident.evidence} />
      <Decision incident={incident} readOnly={historical} notice={connectionIssue} refresh={refresh} />
      <Verification verification={incident.verification} evidence={incident.evidence} href={href} />
      <Findings incident={incident} href={href} />
      <IncidentHistory incident={incident} href={href} />
    </div>
    {evidenceId && <EvidenceDrawer id={evidenceId} record={incident.evidence.find(({ id: evidence }) => evidence === evidenceId)} onClose={() => router.replace(href, { scroll: false })} />}
  </div>;
}
