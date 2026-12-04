'use client';

import { GitPullRequest, ListChecks, PauseCircle, X } from 'lucide-react';
import { useId, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Modal } from '@/components/Modal';
import { readCommand, submitCommand } from '@/lib/api/browser';
import type { Capability, CommandAction, CommandInput, CommandReceipt, FieldDelta, IncidentProjection, Tone } from '@/lib/models';
import { time } from './display';
import { CardHeader, Diff, Notice, Status } from './WorkspaceParts';
import styles from './IncidentWorkspace.module.css';

interface Draft {
  capability: Capability;
  sequence: number;
  planRevision: number;
  scope: string;
  target: string;
  fields: FieldDelta[];
  digest: string;
  arguments: Record<string, string>;
  rationale: string;
  finding: string;
  kind: string;
  edit: Record<string, string>;
  autonomy: string;
  reviewed: boolean;
}

interface Attempt {
  key: string;
  input: CommandInput;
  state: 'unknown' | 'retryable';
}

function makeDraft(incident: IncidentProjection, capability: Capability, previous?: Draft): Draft {
  return {
    capability,
    sequence: incident.sequence,
    planRevision: incident.plan.revision,
    scope: incident.scope,
    target: incident.plan.target,
    fields: incident.plan.fields,
    digest: incident.plan.digest,
    arguments: incident.plan.arguments,
    rationale: previous?.rationale ?? '',
    finding: previous?.finding ?? '',
    kind: previous?.kind ?? 'Configuration',
    edit: Object.fromEntries(incident.plan.fields.map((field) => [field.path, previous?.edit[field.path] ?? field.after ?? ''])),
    autonomy: previous && previous.autonomy < incident.plan.autonomy ? previous.autonomy : 'L0',
    reviewed: false,
  };
}

function commandArguments(draft: Draft) {
  switch (draft.capability.action) {
    case 'approve-revision':
    case 'merge-revert':
    case 'open-revert':
      return { ...draft.arguments, planDigest: draft.digest };
    case 'correct-attribution':
      return { finding: draft.finding, kind: draft.kind };
    case 'edit-plan':
      return Object.fromEntries(Object.entries(draft.edit).map(([path, value]) => [`field:${path}`, value]));
    case 'lower-autonomy':
      return { level: draft.autonomy };
    case 'stop-writes':
      return { level: 'L0', scope: 'global' };
    default:
      return {};
  }
}

const exactActions: CommandAction[] = ['approve-revision', 'open-revert', 'merge-revert', 'stop-writes'];

function failureLabel(status: number) {
  switch (status) {
    case 401: return 'Operator session required';
    case 403: return 'Permission denied';
    case 404: return 'Incident or action no longer available';
    case 409: return 'Review is stale';
    case 410: return 'Approval expired';
    case 422: return 'The API rejected these arguments';
    case 423: return 'The action is held';
    default: return 'Command was refused';
  }
}

function diffBetween(draft: Draft, incident: IncidentProjection) {
  const changed: FieldDelta[] = [];
  if (draft.scope !== incident.scope) changed.push({ path: 'scope', before: draft.scope, after: incident.scope });
  if (draft.target !== incident.plan.target) changed.push({ path: 'target', before: draft.target, after: incident.plan.target });
  const fieldPaths = new Set([...draft.fields, ...incident.plan.fields].map((field) => field.path));
  for (const path of fieldPaths) {
    const prior = draft.fields.find((field) => field.path === path);
    const current = incident.plan.fields.find((field) => field.path === path);
    if (prior?.before !== current?.before || prior?.after !== current?.after) {
      const format = (field?: FieldDelta) => field ? `${field.before ?? 'Unknown'} → ${field.after ?? 'Unknown'}` : 'Unavailable';
      changed.push({ path, before: format(prior), after: format(current) });
    }
  }
  const argumentKeys = new Set([...Object.keys(draft.arguments), ...Object.keys(incident.plan.arguments)]);
  for (const key of argumentKeys) {
    if (draft.arguments[key] !== incident.plan.arguments[key]) changed.push({ path: `Argument ${key}`, before: draft.arguments[key] ?? null, after: incident.plan.arguments[key] ?? null });
  }
  return changed;
}

export function Decision({ incident, readOnly, notice, refresh }: { incident: IncidentProjection; readOnly: boolean; notice?: string; refresh: () => Promise<void> }) {
  const { plan, permissions, verification } = incident;
  const [draft, setDraft] = useState<Draft | null>(null);
  const [draftVisible, setDraftVisible] = useState(false);
  const [feedback, setFeedback] = useState<{ title: string; body: string; tone: Tone } | null>(null);
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [pending, setPending] = useState(false);
  const [conflict, setConflict] = useState(false);
  const inFlight = useRef(false);
  const headingId = useId();

  const ordinary = permissions.capabilities.filter(({ action }) => action !== 'stop-writes' && action !== 'lower-autonomy');
  const autonomy = permissions.capabilities.filter(({ action }) => action === 'stop-writes' || action === 'lower-autonomy');
  const held = plan.guards.find((guard) => guard.status === 'Held');
  const planApplied = Boolean(verification.expectedRevision && verification.appliedRevision === verification.expectedRevision && verification.syncedAt);
  const draftAllowed = draft && permissions.capabilities.some(({ action, allowed }) => action === draft.capability.action && allowed);
  const stale = Boolean(draft && (draft.sequence !== incident.sequence || draft.planRevision !== plan.revision || draft.digest !== plan.digest || draft.scope !== incident.scope || conflict));
  const changedFields = draft && stale ? diffBetween(draft, incident) : [];

  function open(capability: Capability) {
    setFeedback(null);
    setConflict(false);
    setDraft(makeDraft(incident, capability));
    setDraftVisible(true);
  }

  function dismiss() {
    setDraftVisible(false);
    if (!inFlight.current && !attempt) setDraft(null);
  }

  function changeDraft(change: Partial<Draft>) {
    setDraft((current) => current ? { ...current, ...change } : current);
  }

  async function accept(receipt: CommandReceipt) {
    setAttempt(null);
    setDraft(null);
    setDraftVisible(false);
    setFeedback({ title: receipt.state === 'refused' ? 'API recorded a refusal' : 'Command acknowledged', body: `${receipt.message} Command ${receipt.id}${receipt.effectId ? ` · Effect ${receipt.effectId}` : ''}.`, tone: receipt.state === 'refused' ? 'amber' : 'green' });
    await refresh();
  }

  async function reconcile(original: Attempt) {
    const result = await readCommand(incident.id, original.key, AbortSignal.timeout(8_000));
    if (result.ok) {
      await accept(result.data);
    } else if (result.status === 404) {
      setAttempt({ ...original, state: 'retryable' });
      setFeedback({ title: 'Outcome lookup found no command', body: 'You can retry the original submission with the same intent key after reviewing the current projection.', tone: 'amber' });
      await refresh();
    } else {
      setAttempt({ ...original, state: 'unknown' });
      setFeedback({ title: 'Command outcome is uncertain', body: `${result.message} Check the original outcome before submitting another command.`, tone: 'amber' });
    }
  }

  async function run(operation: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true;
    setPending(true);
    try {
      await operation();
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }

  async function send(original: Attempt) {
    const result = await submitCommand(incident.id, original.input, { csrfToken: incident.csrfToken, idempotencyKey: original.key, signal: AbortSignal.timeout(10_000) });
    if (result.ok) {
      await accept(result.data);
    } else if (!result.status || result.status === 408 || result.status >= 500) {
      setAttempt(original);
      await reconcile(original);
    } else {
      setAttempt(null);
      setFeedback({ title: failureLabel(result.status), body: result.message, tone: 'amber' });
      if (result.status === 409) setConflict(true);
      if ([401, 403, 404, 409, 410, 423].includes(result.status)) await refresh();
    }
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft || stale || attempt || !draftAllowed || readOnly) return;
    const input: CommandInput = { action: draft.capability.action, expectedSequence: draft.sequence, expectedPlanRevision: draft.planRevision, scope: draft.scope, arguments: commandArguments(draft), rationale: draft.rationale.trim() };
    void run(() => send({ input, key: crypto.randomUUID(), state: 'unknown' }));
  }

  const buttons = (capabilities: Capability[]) => capabilities.filter((capability) => capability.allowed).map((capability, index) => <button key={capability.action} type="button" className={styles.button} data-tone={capability.action === 'stop-writes' || capability.action === 'reject-plan' ? 'danger' : index === 0 ? 'primary' : undefined} disabled={pending || Boolean(attempt)} onClick={() => open(capability)}>{capability.label}</button>);

  return <aside id="incident-decision" className={styles.decision} aria-label="Current decision">
    <section className={`${styles.card} ${styles.decisionCard}`} data-held={Boolean(incident.held || held)}>
      <CardHeader title="Current decision" secondary={`Revision ${plan.revision} · ${plan.autonomy}`} icon={ListChecks} />
      <Status tone={incident.held || held ? 'amber' : plan.state === 'Applied' || plan.state === 'Approved' ? 'green' : 'neutral'}>{incident.held || held ? 'Held' : plan.state}</Status>
      <h3 className={styles.decisionTitle}>{plan.nextDecision}</h3>
      <p className={styles.caption}>{plan.description}</p>
      <p className={`${styles.caption} ${styles.inline}`}><a href="#incident-diagnosis" className={styles.textLink}>Review diagnosis</a><a href="#incident-verification" className={styles.textLink}>Check recovery hold</a></p>
      {planApplied && verification.symptom === 'Unhealthy' && <Notice tone="red"><b>Revision applied. Payments are still unhealthy.</b><p>{verification.closureReason}</p></Notice>}
      {held && <Notice tone="amber"><PauseCircle size={15} aria-hidden="true" /><b>{held.name} held this action</b><p>{held.reason}</p><p>{held.unblock}</p></Notice>}
      <dl className={styles.metadata}>
        <dt>Action</dt><dd>{plan.title}</dd><dt>Target</dt><dd><code>{plan.target}</code></dd><dt>Owner</dt><dd>{plan.owner}</dd><dt>Expected signal</dt><dd>{plan.expectedSignal}</dd><dt>Recovery hold</dt><dd>{plan.holdMinutes} minutes</dd>
        <dt>Approval</dt><dd><Status tone={plan.approval.state === 'Approved' ? 'green' : 'amber'}>{plan.approval.state}</Status>{plan.approval.actor && ` · ${plan.approval.actor}`}{plan.approval.expiresAt && ` · Expires ${time(plan.approval.expiresAt)}`}</dd>
      </dl>
      <Diff fields={plan.fields} />
      {!readOnly && <div className={styles.actions}>
        {draft && !draftVisible && <button className={styles.button} data-tone="primary" type="button" onClick={() => setDraftVisible(true)}>Resume pending decision</button>}
        {buttons(ordinary)}
      </div>}
      {readOnly ? <p className={styles.caption}>{incident.source.mode === 'live' ? 'Read-only projection' : 'Read-only recorded projection'}</p> : <p className={styles.caption}>{permissions.actor} · {permissions.role} · {permissions.scope}</p>}
      {feedback && !draftVisible && <Notice tone={feedback.tone} announce><b>{feedback.title}</b><p>{feedback.body}</p></Notice>}
      <details className={styles.details}>
        <summary>Exact arguments, risk and approval</summary>
        <dl className={styles.metadata}>
          <dt>Operation</dt><dd>{plan.operation}</dd><dt>Plan ID</dt><dd><code>{plan.id}</code></dd><dt>Digest</dt><dd><code>{plan.digest}</code></dd><dt>Idempotency class</dt><dd>{plan.idempotencyClass}</dd><dt>Reversibility</dt><dd>{plan.reversibility}</dd><dt>Blast radius</dt><dd>{plan.blastRadius}</dd>
        </dl>
        <pre className={styles.record}>{JSON.stringify(plan.arguments, null, 2)}</pre>
      </details>
      <details className={styles.details}>
        <summary>Guard checks ({plan.guards.length})</summary>
        <ol className={styles.guardList}>{plan.guards.map((guard) => <li key={guard.name}><b>{guard.name}</b><Status tone={guard.status === 'Held' ? 'amber' : guard.status === 'Pass' ? 'green' : 'neutral'}>{guard.status}</Status><p>{guard.reason}</p>{guard.unblock && <p><em>{guard.unblock}</em></p>}</li>)}</ol>
      </details>
      {!readOnly && ordinary.some((capability) => !capability.allowed) && <details className={styles.details}>
        <summary>Unavailable decisions</summary>
        <ul className={styles.supportList}>{ordinary.filter((capability) => !capability.allowed).map((capability) => <li key={capability.action}><b>{capability.label}</b> · {capability.reason}</li>)}</ul>
      </details>}
    </section>
    <section className={styles.card} aria-label="Execution progression">
      <CardHeader title="Execution progression" icon={GitPullRequest} />
      <ol className={styles.stepList}>{plan.steps.map((step) => <li key={step.title}><b>{step.title}</b><Status tone={step.status === 'Passed' ? 'green' : step.status === 'Held' ? 'amber' : step.status === 'Failed' ? 'red' : 'neutral'}>{step.status}</Status><p className={styles.muted}>{step.detail}{step.at && <> · <time dateTime={step.at}>{time(step.at)}</time></>}</p></li>)}</ol>
      <dl className={styles.metadata}><dt>Merged</dt><dd><code>{plan.mergedRevision ?? 'Unknown'}</code></dd><dt>Attempted</dt><dd><code>{plan.attemptedRevision ?? 'Unknown'}</code></dd><dt>Applied</dt><dd><code>{plan.appliedRevision ?? 'Unknown'}</code></dd><dt>Controller sync</dt><dd>{time(plan.syncedAt)}</dd><dt>Recorded effects</dt><dd>{plan.effectCount}{plan.effectId && <> · <code>{plan.effectId}</code></>}</dd></dl>
    </section>
    {!readOnly && autonomy.length > 0 && <section className={styles.card}><details className={styles.details}><summary>Autonomy controls</summary><p className={styles.caption}>Stop all agent writes changes the platform to L0 for every incident.</p><div className={styles.actions}>{buttons(autonomy)}</div><ul className={styles.supportList}>{autonomy.filter((capability) => !capability.allowed).map((capability) => <li key={capability.action}>{capability.label} · {capability.reason}</li>)}</ul></details></section>}
    {draft && draftVisible && <Modal className={styles.dialog} labelledBy={headingId} onDismiss={dismiss}>
      <div className={styles.dialogContent}>
        <header className={styles.dialogHeader}>
          <div><span className={styles.identity}>{incident.id} · Revision {draft.planRevision}</span><h2 id={headingId}>{draft.capability.label}</h2></div>
          <button className={styles.iconButton} type="button" aria-label={pending || attempt ? 'Hide pending decision' : 'Close decision'} onClick={dismiss}><X size={18} aria-hidden="true" /></button>
        </header>
        <form className={styles.form} onSubmit={onSubmit}>
          {stale && <Notice tone="amber" announce><b>Review the updated incident before submitting.</b><p>Draft event {draft.sequence}, revision {draft.planRevision}. Current event {incident.sequence}, revision {plan.revision}.</p><Diff fields={changedFields} />{!attempt && draftAllowed && !notice && <button className={styles.button} type="button" disabled={pending} onClick={() => { setDraft(makeDraft(incident, draft.capability, draft)); setFeedback(null); setConflict(false); }}>Review current revision</button>}</Notice>}
          {feedback && <Notice tone={feedback.tone} announce><b>{feedback.title}</b><p>{feedback.body}</p></Notice>}
          {!draftAllowed && <Notice tone="amber">This operator no longer has permission for the action.</Notice>}
          {(draft.capability.action === 'confirm-attribution' || draft.capability.action === 'correct-attribution') && <Notice><b>AI leading cause · {incident.findings.leading.kind}</b><p>{incident.findings.leading.title}</p><p>{incident.findings.leading.explanation}</p></Notice>}
          {draft.capability.action === 'close-incident' && <Notice tone="green"><b>{verification.closureReason}</b><p>{verification.observed}</p></Notice>}
          {draft.capability.action === 'correct-attribution' && <>
            <label>Finding<input required value={draft.finding} disabled={pending || Boolean(attempt)} onChange={(event) => changeDraft({ finding: event.target.value })} /></label>
            <label>Cause kind<select value={draft.kind} disabled={pending || Boolean(attempt)} onChange={(event) => changeDraft({ kind: event.target.value })}>{['Configuration', 'Workload', 'Dependency', 'Evidence gap'].map((kind) => <option key={kind}>{kind}</option>)}</select></label>
          </>}
          {draft.capability.action === 'edit-plan' && draft.fields.map((field) => <label key={field.path}>{field.path}<input value={draft.edit[field.path]} disabled={pending || Boolean(attempt)} onChange={(event) => changeDraft({ edit: { ...draft.edit, [field.path]: event.target.value } })} /></label>)}
          {draft.capability.action === 'lower-autonomy' && <label>Requested autonomy<select value={draft.autonomy} disabled={pending || Boolean(attempt)} onChange={(event) => changeDraft({ autonomy: event.target.value })}>{['L0', 'L1', 'L2'].filter((level) => level < plan.autonomy).map((level) => <option key={level}>{level}</option>)}</select></label>}
          {exactActions.includes(draft.capability.action) && <>
            <p className={styles.caption}>Scope <b>{draft.capability.action === 'stop-writes' ? 'Platform-wide · L0' : draft.scope}</b> · Target <code>{draft.target}</code></p>
            {draft.capability.action !== 'stop-writes' && <><Diff fields={draft.fields} /><pre className={styles.record}>{JSON.stringify(commandArguments(draft), null, 2)}</pre></>}
            <label className={styles.review}><input type="checkbox" checked={draft.reviewed} disabled={pending || Boolean(attempt)} onChange={(event) => changeDraft({ reviewed: event.target.checked })} />I reviewed the exact scope and arguments</label>
          </>}
          <label>Rationale<textarea required value={draft.rationale} disabled={pending || Boolean(attempt)} onChange={(event) => changeDraft({ rationale: event.target.value })} /></label>
          <div className={styles.actions}>
            {attempt ? <>
              <button type="button" className={styles.button} disabled={pending} onClick={() => { void run(() => reconcile(attempt)); }}>Check original outcome</button>
              {attempt.state === 'retryable' && <button type="button" className={styles.button} disabled={pending || stale || !draftAllowed || Boolean(notice)} onClick={() => { void run(() => send(attempt)); }}>Retry original command</button>}
              {attempt.state === 'retryable' && <button type="button" className={styles.button} disabled={pending} onClick={() => { setAttempt(null); setFeedback(null); }}>Continue editing</button>}
            </> : <>
              <button type="submit" className={styles.button} data-tone="primary" disabled={pending || stale || !draftAllowed || Boolean(notice) || !draft.rationale.trim() || (exactActions.includes(draft.capability.action) && !draft.reviewed)}>{pending ? 'Submitting…' : draft.capability.label}</button>
              <button type="button" className={styles.button} disabled={pending} onClick={dismiss}>Cancel</button>
            </>}
          </div>
        </form>
      </div>
    </Modal>}
  </aside>;
}
