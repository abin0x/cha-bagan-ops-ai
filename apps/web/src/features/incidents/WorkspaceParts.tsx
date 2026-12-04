import Link from 'next/link';
import type { LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';
import type { EvidenceRecord, FieldDelta, Tone } from '@/lib/models';
import { withQuery } from './display';
import styles from './IncidentWorkspace.module.css';

export function Status({ children, tone = 'neutral' }: { children: ReactNode; tone?: Tone }) {
  return <span className={styles.pill} data-tone={tone}>{children}</span>;
}

export function CardHeader({ title, secondary, icon: Icon }: { title: string; secondary?: string; icon?: LucideIcon }) {
  return <header className={styles.cardHeader}><h2>{Icon && <Icon size={16} aria-hidden="true" />}{title}</h2>{secondary && <span>{secondary}</span>}</header>;
}

export function Notice({ children, tone = 'neutral', announce = false }: { children: ReactNode; tone?: Tone; announce?: boolean }) {
  return <div className={styles.notice} data-tone={tone} role={announce ? 'status' : undefined}>{children}</div>;
}

export function Diff({ fields }: { fields: FieldDelta[] }) {
  if (!fields.length) return <p className={styles.caption}>No field changes are recorded for this action.</p>;
  return <div className={styles.tableWrap}><table className={`${styles.table} ${styles.diff}`}>
    <thead><tr><th scope="col">Field</th><th scope="col">Before</th><th scope="col">After</th></tr></thead>
    <tbody>{fields.map((field) => <tr key={field.path}><th scope="row"><code>{field.path}</code></th><td><code>{field.before ?? 'Unknown'}</code></td><td><code>{field.after ?? 'Unknown'}</code></td></tr>)}</tbody>
  </table></div>;
}

export function EvidenceLink({ id, evidence, href, concise = false }: { id: string; evidence: EvidenceRecord[]; href: string; concise?: boolean }) {
  const record = evidence.find((item) => item.id === id);
  return <Link className={styles.textLink} href={withQuery(href, 'evidence', id)} prefetch={false} scroll={false} data-modal-trigger={id}>{concise ? id : (record?.title ?? id)}{record?.untrusted ? ' (untrusted)' : ''}</Link>;
}
