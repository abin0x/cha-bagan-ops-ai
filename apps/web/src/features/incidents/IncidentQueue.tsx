import { Activity, AlertTriangle, ArrowUpRight, Clock3, List, Pause, Search } from 'lucide-react';
import Link from 'next/link';
import type { IncidentSummary, SourceContext } from '@/lib/models';
import { CopyQueueLink } from './CopyQueueLink';
import { count, humanize, rate, sourceLabel, time, withQuery } from './display';
import styles from './IncidentQueue.module.css';

interface QueueProps {
  incidents: IncidentSummary[];
  mode: 'live' | 'fixture';
  search?: string;
  status?: string;
  scope?: string;
  observedAt?: string;
  source?: SourceContext;
  error?: string;
  statusCode?: number;
}

export function IncidentQueue({ incidents, mode, search = '', status = 'all', scope = '', observedAt, source, error, statusCode }: QueueProps) {
  const queueHref = mode === 'fixture' ? '/incidents?mode=fixture' : '/incidents';
  const query = search.trim().toLowerCase();
  const rows = incidents.filter((incident) => {
    if (scope && incident.scope !== scope) return false;
    if (status === 'open' && incident.lifecycle === 'RESOLVED') return false;
    if (status === 'held' && !incident.held) return false;
    if (status === 'review' && !['NEEDS_REVIEW', 'AWAITING_APPROVAL', 'ATTRIBUTING'].includes(incident.lifecycle)) return false;
    return !query || [incident.id, incident.caseId, incident.title, incident.journey, incident.scope, incident.owner].some((value) => value.toLowerCase().includes(query));
  });
  const scopes = Array.from(new Set([...(scope ? [scope] : []), ...incidents.map((row) => row.scope)])).sort();
  const denied = statusCode === 401 || statusCode === 403;

  return (
    <div className={styles.page}>
      <header className={styles.intro}>
        <div>
          <h1>Incident queue</h1>
          <p>Review payment impact, attribution and pending decisions.</p>
        </div>
        <div className={styles.source}>
          <strong>{sourceLabel(source?.mode ?? (mode === 'fixture' ? 'team-generated' : 'live'))} · {source?.profile ?? 'Kolapata Pay'}</strong>
          <span>Last observation <time dateTime={observedAt}>{time(observedAt)}</time></span>
        </div>
      </header>
      {!error && (
        <section className={styles.metrics} aria-label="Queue totals">
          <div className={styles.metric}><span>Open incidents</span><strong>{count(incidents.filter((row) => row.lifecycle !== 'RESOLVED').length)}</strong><i><List size={18} aria-hidden="true" /></i></div>
          <div className={styles.metric}><span>Held decisions</span><strong>{count(incidents.filter((row) => row.held).length)}</strong><i className={styles.warning}><Pause size={17} aria-hidden="true" /></i></div>
          <div className={styles.metric}><span>SEV-1 incidents</span><strong>{count(incidents.filter((row) => row.severity === 'SEV-1' && row.lifecycle !== 'RESOLVED').length)}</strong><i className={styles.danger}><Activity size={18} aria-hidden="true" /></i></div>
        </section>
      )}
      <section className={styles.queue} aria-labelledby="active-incidents">
        <header className={styles.queueHeader}>
          <h2 id="active-incidents">Incidents {!error && <span>{rows.length}</span>}</h2>
          <form className={styles.filters} action="/incidents" method="get">
            {mode === 'fixture' && <input type="hidden" name="mode" value="fixture" />}
            <label className={styles.search}>
              <span className={styles.srOnly}>Search incidents</span>
              <Search size={15} aria-hidden="true" />
              <input type="search" name="q" defaultValue={search} placeholder="ID, payment route, merchant…" />
            </label>
            <label><span className={styles.srOnly}>Incident status</span>
              <select name="status" defaultValue={status}>
                <option value="all">All statuses</option><option value="open">Open</option><option value="held">Held</option><option value="review">Review</option>
              </select>
            </label>
            <label><span className={styles.srOnly}>Incident scope</span>
              <select name="scope" defaultValue={scope}>
                <option value="">All scopes</option>{scopes.map((option) => <option key={option} value={option}>{option}</option>)}
              </select>
            </label>
            <button className={styles.button} type="submit">Filter</button>
            <CopyQueueLink />
          </form>
        </header>
        {error ? (
          <div className={styles.empty} role="status"><AlertTriangle size={22} aria-hidden="true" /><h3>{denied ? 'Incident access required' : 'Incident data unavailable'}</h3><p>{error}</p><Link href={queueHref} prefetch={false}>Reload queue</Link></div>
        ) : rows.length === 0 ? (
          <div className={styles.empty}><Clock3 size={22} aria-hidden="true" /><h3>{incidents.length ? 'No matching incidents' : 'The incident queue is empty'}</h3><p>{incidents.length ? 'Change the search or status filter to see more incidents.' : 'The source reported no incidents in the available scope.'}</p>{incidents.length > 0 && <Link href={queueHref}>Clear filters</Link>}</div>
        ) : (
          <div className={styles.tableWrap} role="region" aria-label="Incident table" tabIndex={0}>
            <table className={styles.table}>
              <thead><tr><th scope="col">Incident / scope</th><th scope="col">Severity</th><th scope="col">Lifecycle</th><th scope="col">Attribution</th><th scope="col">Customer impact</th><th scope="col">Next decision</th><th scope="col">Owner / observed</th></tr></thead>
              <tbody>{rows.map((row) => (
                <tr key={row.id}>
                  <td><div className={styles.rowIdentity}><Link className={styles.rowLink} href={withQuery(`/incidents/${encodeURIComponent(row.id)}`, 'mode', mode === 'fixture' ? 'fixture' : undefined)}>{row.id}<ArrowUpRight size={13} aria-hidden="true" /></Link><b>{row.title}</b></div><span className={styles.small}>{row.journey} · {row.scope}</span></td>
                  <td><span className={styles.pill} data-tone={row.severity === 'SEV-1' ? 'danger' : row.severity === 'SEV-2' ? 'warning' : 'neutral'}>{row.severity}</span></td>
                  <td><span className={styles.pill} data-tone={row.held || row.lifecycle === 'ESCALATED' ? 'warning' : row.lifecycle === 'RESOLVED' ? 'success' : 'neutral'}>{humanize(row.lifecycle)}</span></td>
                  <td>{row.attribution}</td>
                  <td><span className={styles.impact}>{row.failed == null || row.total == null ? 'Unknown' : `${count(row.failed)} / ${count(row.total)} failed`}</span><span className={`${styles.small} ${styles.number}`}>{rate(row.failed, row.total)}</span></td>
                  <td>{row.nextDecision}</td>
                  <td>{row.owner}<time className={`${styles.small} ${styles.number}`} dateTime={row.observedAt}>{time(row.observedAt)}</time></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
