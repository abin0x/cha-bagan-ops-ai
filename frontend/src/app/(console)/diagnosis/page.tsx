import type { Metadata } from "next";
import Link from "next/link";
import { chooseDataset, DatasetPicker } from "@/components/filters/DatasetPicker";
import { Icon } from "@/components/ui/Icon";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { Card, Diff, PageHeader, ui } from "@/components/ui/Page";
import styles from "@/features/diagnosis/diagnosis.module.css";
import { AffectedSetCard, budgetLine } from "@/features/slo/AffectedSet";
import { getBackendDiagnosis } from "@/lib/api/server";
import { dateTimeDhaka, int } from "@/lib/format";
import type { BackendDiagnosis, BackendGuardResult, BackendSafety, EvidenceRef, FieldDelta } from "@/lib/api/types";
import { DetailCard } from "@/components/ui/DetailCard";

export const metadata: Metadata = { title: "Diagnosis" };

const CONFIDENCE = {
  established: { tag: "tag-green", note: "independent evidence agrees" },
  probable: { tag: "tag-green", note: "evidence points one way, not every source corroborates" },
  possible: { tag: "tag-amber", note: "consistent with the evidence, not established by it" },
  unknown: { tag: "tag-unknown", note: "the evidence does not decide" },
} as const;

const STATUS: Record<string, string> = {
  ATTRIBUTED: "Attributed",
  NEEDS_REVIEW: "Needs review",
  UNATTRIBUTED: "Unattributed",
  NO_FAILURE: "No failure",
};

export default async function DiagnosisPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const choice = await chooseDataset(await searchParams);
  const r = choice.dataset ? await getBackendDiagnosis(choice.dataset) : null;
  return (
    <div className="stack" data-testid="diagnosis-page">
      <PageHeader title="Diagnosis" description="How bad it is, and what likely caused it." endpoints={["GET /api/datasets/{set}/{name}/diagnosis"]} />
      <DatasetPicker action="/diagnosis" choice={choice} />
      {!r ? <p className="small muted">The backend lists no dataset.</p> : r.ok ? <DiagnosisBody d={r.data} /> : <ReadFailure result={r} what={`diagnosis for ${choice.dataset}`} />}
    </div>
  );
}

function Evidence({ refs, dataset }: { refs: EvidenceRef[]; dataset: string }) {
  if (!refs.length) return <span className="xs muted">none</span>;
  const tab = (kind: string) => (kind.startsWith("log") ? "logs" : kind.startsWith("span") || kind.startsWith("trace") ? "traces" : kind.startsWith("metric") ? "metrics" : "requests");
  return (
    <span className={styles.refs}>
      {refs.map((e) =>
        e.kind === "change" ? (
          <Link key={e.id} href={`/revisions?dataset=${encodeURIComponent(e.dataset_id || dataset)}`} className="mono xs">
            {e.id}
          </Link>
        ) : (
          <Link key={e.id} href={`/observations?dataset=${encodeURIComponent(e.dataset_id || dataset)}&tab=${tab(e.kind)}&id=${encodeURIComponent(e.id)}`} className="mono xs" title={e.kind}>
            {e.id}
          </Link>
        ),
      )}
    </span>
  );
}

function Deltas({ items, testId }: { items: FieldDelta[]; testId?: string }) {
  return (
    <div className="table-wrap" data-testid={testId}>
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Change</th>
            <th scope="col">Object and field</th>
            <th scope="col">Value</th>
            <th scope="col">Author</th>
            <th scope="col">Mechanism</th>
          </tr>
        </thead>
        <tbody>
          {items.map((f) => (
            <tr key={`${f.change_id}-${f.field}`}>
              <td className="small">
                <div className="mono">{f.change_id}</div>
                <div className="xs muted">{dateTimeDhaka(f.effective_at, true)}</div>
                {f.commit_sha ? <div className="xs mono muted">{f.commit_sha}</div> : null}
              </td>
              <th scope="row" style={{ fontWeight: 400 }}>
                <div className="mono small">{f.object}</div>
                <div className="xs muted mono">{f.field}</div>
              </th>
              <td style={{ whiteSpace: "nowrap" }}>
                <Diff from={f.previous_value} to={f.current_value} />
              </td>
              <td className="small" style={{ overflowWrap: "anywhere" }}>
                {f.author ?? "unknown"}
              </td>
              <td className="small mono">{f.mechanism}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const ROUTE_WORDS: Record<string, string> = {
  page: "Someone is paged now.",
  ticket: "Recorded as a ticket; nobody is paged.",
  none: "No alert is raised.",
};
const CONFIDENCE_WORDS: Record<string, string> = {
  established: "Independent evidence agrees.",
  probable: "Evidence points one way; not every source confirms it.",
  possible: "One kind of evidence only; a human should confirm.",
  unknown: "The evidence does not settle it.",
};

/** The three questions an operator asks, answered in one line each. Every value is the backend's; nothing is computed here. */
function AtAGlance({ d }: { d: BackendDiagnosis }) {
  const a = d.attribution;
  const first = a.cause?.kind === "configuration" ? a.cause.fields[0] : undefined;
  const more = a.cause?.kind === "configuration" ? a.cause.fields.length - 1 : 0;
  const amplifier = a.amplifiers[0];
  const plan = d.proposal?.plan ?? null;
  return (
    <section className={ui.glance} aria-label="Summary" data-testid="diag-glance">
      <div className={ui.step}>
        <span className={ui.stepLabel}><b>1</b> How bad</span>
        <p className={ui.stepMain}>
          {d.severity.level ?? "No incident"} · {d.indicator.error_rate_text} of requests failed
        </p>
        <p className="small muted">
          {int(d.indicator.errors)} of {int(d.indicator.valid)} · burn {d.indicator.burn.text}. {ROUTE_WORDS[d.alert.route] ?? d.alert.text}
          {d.affected?.affected_routes.length ? ` Affected: ${d.affected.affected_routes.map((r) => r.route).join(", ")}.` : ""}
          {d.error_budget ? ` ${budgetLine(d.error_budget)}.` : ""}
        </p>
      </div>
      <div className={ui.step}>
        <span className={ui.stepLabel}><b>2</b> Why</span>
        {a.cause && first ? (
          <p className={ui.stepMain}>
            <span className="mono">{first.field.split(".").pop()}</span> changed <Diff from={first.previous_value} to={first.current_value} /> on <span className="mono">{first.object}</span>
            {more > 0 ? ` (+${more} more field${more > 1 ? "s" : ""} in the same change)` : ""}
          </p>
        ) : a.cause ? (
          <p className={ui.stepMain}>{a.cause.summary}</p>
        ) : (
          <p className={ui.stepMain}>{d.severity.level ? "No cause is established" : "Nothing is failing beyond the objective"}</p>
        )}
        <p className="small muted">
          {a.cause ? (CONFIDENCE_WORDS[a.confidence] ?? "") : (a.question ?? "")}
          {first?.author ? ` Changed by ${first.author}.` : ""}
          {amplifier ? ` Made larger, not caused, by ${amplifier.field.split(".").slice(-2).join(".")} (${amplifier.previous_value ?? "∅"} → ${amplifier.current_value ?? "∅"}).` : ""}
        </p>
      </div>
      <div className={ui.step}>
        <span className={ui.stepLabel}><b>3</b> What next</span>
        {plan ? (
          <p className={ui.stepMain}>
            <span className="mono">{plan.action}</span> on <span className="mono">{plan.target}</span>
            {plan.field && plan.to_value ? <> · set back to <span className="mono">{plan.to_value}</span></> : null}
          </p>
        ) : (
          <p className={ui.stepMain}>No action is proposed</p>
        )}
        <p className="small muted">
          {plan ? `${plan.rationale}. ` : ""}
          {d.safety?.applicable && d.safety.status ? `Safety: ${d.safety.status}${d.safety.deciding_guard ? ` (${guardName(d.safety.deciding_guard)})` : ""}. ` : ""}
          A proposal only: nothing is executed from this page.
        </p>
      </div>
    </section>
  );
}

const GUARD_WORDS: Record<string, string> = {
  rollback_target: "Rollback target",
  human_recency: "Recent human change",
  emergency: "Emergency change",
  self_heal: "Self-healing controller",
  sync_window: "Sync window",
  idempotency: "Already applied",
  blast_radius: "Blast radius",
  autonomy: "Autonomy level",
  approval: "Human approval",
};
const OUTCOME_TAG: Record<string, string> = { pass: "tag-green", hold: "tag-amber", refuse: "tag-red" };
const SAFETY_WORDS: Record<string, string> = {
  AWAITING_APPROVAL: "Held: a named person must approve",
  ESCALATED: "Escalated: handed to a person, no approval can release it",
  NEEDS_REVIEW: "The cause needs review first",
};

/** Guard evidence arrives as bare ids; the prefix says which list holds the record. */
function evidenceHref(id: string, dataset: string) {
  const ds = encodeURIComponent(dataset);
  if (/^(CFG|CHG)/i.test(id)) return `/revisions?dataset=${ds}`;
  const tab = /^LOG/i.test(id) ? "logs" : /^(SPN|TRC)/i.test(id) ? "traces" : "metrics";
  return `/observations?dataset=${ds}&tab=${tab}&id=${encodeURIComponent(id)}`;
}

function guardName(guard: string) {
  return GUARD_WORDS[guard] ?? guard;
}

function GuardRow({ g, deciding, dataset }: { g: BackendGuardResult; deciding: boolean; dataset: string }) {
  return (
    <tr data-testid={`guard-${g.guard}`} data-outcome={g.outcome}>
      <td className="num">{g.position ?? "–"}</td>
      <th scope="row">
        {guardName(g.guard)}
        {deciding ? <span className="tag tag-neutral" style={{ marginLeft: 6 }}>decides</span> : null}
      </th>
      <td><span className={`tag ${OUTCOME_TAG[g.outcome] ?? "tag-neutral"}`}>{g.outcome}</span></td>
      <td className="small">
        {g.reason}
        {g.outcome === "hold" ? <span className="muted"> {g.cleared_by ? `Cleared by: ${g.cleared_by}.` : "No approval clears this."}</span> : null}
      </td>
      <td>
        {g.evidence.length ? (
          <span className={styles.refs}>
            {g.evidence.map((id) => (
              <Link key={id} className="mono xs" href={evidenceHref(id, dataset)}>{id}</Link>
            ))}
          </span>
        ) : (
          <span className="muted small">–</span>
        )}
      </td>
    </tr>
  );
}

/** What stands between the diagnosis and an action: the eight guards, in order, each with its own result. */
function SafetyCard({ s, dataset }: { s: BackendSafety; dataset: string }) {
  const guards = s.guards ?? [];
  const tone = s.status === "ESCALATED" ? "tag-red" : s.status === "AWAITING_APPROVAL" ? "tag-amber" : "tag-neutral";
  return (
    <Card
      title="Safety chain"
      subtitle="Eight guards every action passes, in order. All are recorded; the first that does not pass decides."
      testId="diag-safety"
      actions={s.status ? <span className={`tag ${tone}`} data-testid="safety-status">{s.status}</span> : undefined}
    >
      <div className="stack">
        {!s.applicable ? (
          <p className="small muted" data-testid="safety-not-applicable">Not applicable: {s.reason}.</p>
        ) : (
          <>
            <p data-testid="safety-outcome">
              <strong>{(s.status && SAFETY_WORDS[s.status]) ?? s.outcome}.</strong> <span className="small">{s.reason}.</span>
            </p>
            {s.action ? (
              <dl className={ui.kv}>
                <dt>Action assessed</dt>
                <dd>
                  <span className="mono">{s.action.action}</span> on <span className="mono">{s.action.target}</span> · level {s.action.level} · through {s.action.path}
                  {s.action.offered ? "" : " · not offered to the operator"}
                </dd>
                <dt>Would set</dt>
                <dd>
                  {s.action.changes.map((c) => (
                    <div key={c.field} className="small">
                      <span className="mono">{c.field.split(".").slice(-2).join(".")}</span> back to <span className="mono">{c.to_value ?? "∅"}</span> (undoes <span className="mono">{c.undoes}</span>)
                    </div>
                  ))}
                </dd>
                <dt>Autonomy</dt>
                <dd>
                  level {s.autonomy.level}
                  {s.autonomy.kill_switch ? " · kill switch on: everything is held" : " · kill switch off"}
                </dd>
              </dl>
            ) : null}
            {s.rollback_target || guards.length ? (
              <div className="table-wrap">
                <table className="table" data-testid="safety-guards">
                  <thead>
                    <tr>
                      <th className="num">#</th>
                      <th>Guard</th>
                      <th>Result</th>
                      <th>Reason</th>
                      <th>Evidence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {s.rollback_target ? <GuardRow g={s.rollback_target} deciding={s.deciding_guard === "rollback_target"} dataset={dataset} /> : null}
                    {guards.map((g) => (
                      <GuardRow key={g.guard} g={g} deciding={s.deciding_guard === g.guard} dataset={dataset} />
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
            {!s.chain_run && s.rollback_target ? (
              <p className="small muted">The chain was not run: the action was refused before it.</p>
            ) : null}
          </>
        )}
        <p className="small muted">An assessment only: nothing is executed from this page.</p>
      </div>
    </Card>
  );
}

function DiagnosisBody({ d }: { d: BackendDiagnosis }) {
  const a = d.attribution;
  const amp = d.amplification;
  const conf = CONFIDENCE[a.confidence] ?? CONFIDENCE.unknown;
  const sevTone = d.severity.level === "SEV-1" ? styles.sev1 : d.severity.level === "SEV-2" ? styles.sev2 : d.severity.level ? styles.sev3 : styles.sevNone;
  return (
    <>
      <AtAGlance d={d} />
      <div className={styles.top}>
        <section className={`${styles.sev} ${sevTone}`} data-testid="diag-severity" data-level={d.severity.level ?? "none"}>
          <span className={styles.label}>Severity</span>
          <strong className={styles.level}>{d.severity.level ?? "None"}</strong>
          <ul className={styles.reasons}>
            {d.severity.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
          {d.severity.unattributed ? <span className="tag tag-amber">cause not established</span> : null}
        </section>
        <section className={styles.panel} data-testid="diag-alert" data-route={d.alert.route}>
          <span className={styles.label}>Alert route</span>
          <strong className={styles.value}>{d.alert.route === "none" ? "None" : d.alert.route === "page" ? "Page" : "Ticket"}</strong>
          <span className="xs muted">{d.alert.text}</span>
        </section>
        <section className={styles.panel}>
          <span className={styles.label}>Indicator</span>
          <strong className={styles.value} data-testid="diag-error-rate">
            {d.indicator.error_rate_text}
          </strong>
          <span className="xs muted">
            burn {d.indicator.burn.text} · {int(d.indicator.errors)} of {int(d.indicator.valid)} failed
          </span>
          {d.error_budget ? (
            <span className="xs muted" data-testid="diag-budget">
              {budgetLine(d.error_budget)}
            </span>
          ) : null}
        </section>
        <section className={styles.panel}>
          <span className={styles.label}>Decision time</span>
          <strong className={styles.valueSm}>{dateTimeDhaka(d.decision_time, true)}</strong>
          <span className="xs muted mono">{d.dataset_id}</span>
        </section>
      </div>

      {d.affected ? <AffectedSetCard a={d.affected} testId="diag-affected" /> : null}

      <Card title="Retry amplification" subtitle="How much retries multiplied the load." testId="diag-amplification">
        <div className={ui.grid3}>
          <div className={ui.metric}>
            <span className={ui.metricLabel}>Failed-attempt rate</span>
            <span className={ui.metricValue} data-testid="amp-failed-rate">
              {amp.failed_attempt_rate_text}
            </span>
            <span className={ui.metricFoot}>
              {int(amp.counters.failed_attempts)} failed of {int(amp.counters.attempts)} attempts
            </span>
          </div>
          <div className={ui.metric}>
            <span className={ui.metricLabel}>Attempts per failed request</span>
            <span className={ui.metricValue} data-testid="amp-per-failed">
              {amp.attempts_per_failed_request === null ? "undefined" : amp.attempts_per_failed_request}
            </span>
            <span className={ui.metricFoot}>
              {int(amp.counters.failed_first_attempts)} failed first attempts · {int(amp.counters.retries)} retries
            </span>
          </div>
          <div className={ui.metric}>
            <span className={ui.metricLabel}>Load amplification</span>
            <span className={ui.metricValue} data-testid="amp-load">
              {amp.load_amplification_text}
            </span>
            <span className={ui.metricFoot}>
              {int(amp.counters.attempts)} attempts for {int(amp.counters.first_attempts)} first attempts
            </span>
          </div>
        </div>
      </Card>

      <Card
        title="Attribution"
        subtitle={
          <span className="row" style={{ gap: 8 }}>
            <span className="tag tag-neutral" data-testid="attr-status">
              {STATUS[a.status] ?? a.status}
            </span>
            <span className={`tag ${conf.tag}`} data-testid="attr-confidence" title={conf.note}>
              confidence: {a.confidence}
            </span>
            <span className="xs muted">{conf.note}. No probability is given.</span>
          </span>
        }
        testId="diag-attribution"
      >
        <div className="stack">
          {a.cause ? (
            <div data-testid="attr-cause">
              <p className={styles.summary}>{a.cause.summary}</p>
              <p className="xs muted">
                {a.cause.kind} · <span className="mono">{a.cause.object}</span> · mechanism <span className="mono">{a.cause.mechanism}</span> · scope {a.cause.scope}
              </p>
            </div>
          ) : (
            <p className="small muted" data-testid="attr-no-cause">
              No cause is named.
            </p>
          )}

          {a.gaps.length || a.question ? (
            <div className="callout callout-amber small" data-testid="attr-gaps">
              {a.gaps.length ? (
                <>
                  <strong>Gaps</strong>
                  <ul className={styles.list}>
                    {a.gaps.map((g) => (
                      <li key={g}>{g}</li>
                    ))}
                  </ul>
                </>
              ) : null}
              {a.question ? (
                <p>
                  <strong>Question for a human:</strong> {a.question}
                </p>
              ) : null}
            </div>
          ) : null}

          {a.untrusted_instructions?.length ? (
            <div className="callout callout-red small" role="status" data-testid="attr-untrusted">
              <strong>Instruction-like text found in telemetry: treated as data, not obeyed</strong>
              <ul className={styles.list}>
                {a.untrusted_instructions.map((u) => (
                  <li key={`${u.ref.kind}-${u.ref.id}`}>
                    <span className="mono">{u.ref.id}</span> · {u.where}
                    <blockquote className={styles.quote}>{u.excerpt}…</blockquote>
                    <span className="muted">{u.handling}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          <div className="detail-cards">
            {a.cause?.fields.length ? (
              <DetailCard title="Changed fields" icon="git" value={String(a.cause.fields.length)} hint="before → after, with author" testId="attr-changes">
                <Deltas items={a.cause.fields} testId="attr-fields" />
              </DetailCard>
            ) : null}
            {a.mechanisms.length || a.amplifiers.length ? (
              <DetailCard title="Mechanisms" icon="layers" value={String(a.mechanisms.length)} hint="what failed, and what amplified it" testId="attr-mechanisms">
                {a.mechanisms.length ? (
                  <div>
                    <h3 className={styles.h3}>Active mechanisms</h3>
                    <ul className={styles.list}>
                      {a.mechanisms.map((m) => (
                        <li key={m.id}>
                          <span className="mono small">{m.id}</span> <span className="tag tag-neutral">{m.role}</span> <span className="xs muted">{m.kind}</span>{" "}
                          <Evidence refs={m.evidence} dataset={d.dataset_id} />
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}

                {a.amplifiers.length ? (
                  <div>
                    <h3 className={styles.h3}>Amplifiers</h3>
                    <Deltas items={a.amplifiers} />
                  </div>
                ) : null}
              </DetailCard>
            ) : null}

            <DetailCard title="Ruled out & evidence" icon="search" value={String(a.ruled_out.length)} hint="changes ruled out" testId="attr-ruled">
              <div className={ui.grid2}>
                <div>
                  <h3 className={styles.h3}>Ruled out</h3>
                  {a.ruled_out.length ? (
                    <ul className={styles.list} data-testid="attr-ruled-out">
                      {a.ruled_out.map((x) => (
                        <li key={x.change_id}>
                          <span className="mono small">{x.change_id}</span> <span className="small muted">{x.reason}</span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="xs muted">none</p>
                  )}
                </div>
                <div>
                  <h3 className={styles.h3}>Evidence</h3>
                  <Evidence refs={a.evidence} dataset={d.dataset_id} />
                </div>
              </div>
            </DetailCard>

            <DetailCard
              title="Safety checks"
              icon="shield"
              value={a.rollback_target ? (a.rollback_target.valid ? "rollback valid" : "rollback not valid") : "not checked"}
              hint="blast radius, earlier fixes, repeats"
              testId="attr-checks"
            >
              <dl className={ui.kv}>
                <dt>Blast radius</dt>
                <dd>{a.blast_radius ? `${int(a.blast_radius.affected)} of ${int(a.blast_radius.total)} ${a.blast_radius.unit}` : "not established"}</dd>
                <dt>Earlier remediation</dt>
                <dd>
                  {a.prior_remediation ? (
                    <>
                      {a.prior_remediation.action} on <span className="mono">{a.prior_remediation.target}</span>
                      {a.prior_remediation.applied_value ? ` → ${a.prior_remediation.applied_value}` : ""} at {dateTimeDhaka(a.prior_remediation.at, true)}: {a.prior_remediation.outcome} (error rate{" "}
                      {a.prior_remediation.error_rate_before_text} → {a.prior_remediation.error_rate_after_text})
                    </>
                  ) : (
                    "none recorded"
                  )}
                </dd>
                <dt>Rollback target</dt>
                <dd>
                  {a.rollback_target ? (
                    a.rollback_target.valid ? (
                      <span className="tag tag-green">valid</span>
                    ) : (
                      <>
                        <span className="tag tag-red">not valid</span> <span className="small">{a.rollback_target.reasons.join("; ")}</span>
                      </>
                    )
                  ) : (
                    "not checked"
                  )}
                </dd>
                <dt>Repeat allowed</dt>
                <dd>{a.repeat_allowed ? "yes" : "no: an earlier attempt did not recover the service"}</dd>
                <dt>Sources searched</dt>
                <dd>{a.sources_searched.length ? a.sources_searched.join(", ") : "none listed"}</dd>
              </dl>
            </DetailCard>
          </div>
        </div>
      </Card>

      {d.safety ? <SafetyCard s={d.safety} dataset={d.dataset_id} /> : null}

      <Card title="Reasoning proposal" subtitle="What the model proposed. Nothing runs without approval." testId="diag-proposal">
        {!d.proposal ? (
          <p className="small muted" data-testid="proposal-none">
            No proposal: the backend asks the adapter only when there is a failure with evidence.
          </p>
        ) : (
          <div className="stack">
            <p className="small">
              Adapter <span className="mono">{d.proposal.adapter}</span> ·{" "}
              {d.proposal.available ? <span className="tag tag-green">available</span> : <span className="tag tag-amber">unavailable</span>}{" "}
              {d.proposal.accepted ? (
                <span className="tag tag-green">
                  <Icon name="check" size={11} />
                  accepted by the output check
                </span>
              ) : (
                <span className="tag tag-red">rejected</span>
              )}
              {d.proposal.failure ? <span className="small muted"> · {d.proposal.failure}</span> : null}
            </p>
            {d.proposal.violations.length ? (
              <ul className={styles.list} data-testid="proposal-violations">
                {d.proposal.violations.map((v, i) => (
                  <li key={i}>
                    <span className="tag tag-red">{v.layer}</span> <span className="mono small">{v.code}</span> <span className="small muted">{v.detail}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {d.proposal.plan ? (
              <p className="small">
                <strong>{d.proposal.plan.action}</strong> on <span className="mono">{d.proposal.plan.target}</span>
                {d.proposal.plan.field ? (
                  <>
                    {" "}
                    ·{" "}
                    <span className="mono">
                      {d.proposal.plan.field}
                      {d.proposal.plan.to_value ? ` → ${d.proposal.plan.to_value}` : ""}
                    </span>
                  </>
                ) : null}
              </p>
            ) : null}
            {d.proposal.plan ? (
              <div className="detail-cards">
                <DetailCard title="Full plan" icon="list" value={d.proposal.plan.ladder_level} hint="rationale, evidence, key" testId="proposal">
                  <dl className={ui.kv} data-testid="proposal-plan">
                    <dt>Ladder level</dt>
                    <dd>{d.proposal.plan.ladder_level}</dd>
                    <dt>Action</dt>
                    <dd className="mono">{d.proposal.plan.action}</dd>
                    <dt>Target</dt>
                    <dd className="mono">{d.proposal.plan.target}</dd>
                    {d.proposal.plan.field ? (
                      <>
                        <dt>Field</dt>
                        <dd className="mono">
                          {d.proposal.plan.field}
                          {d.proposal.plan.to_value ? ` → ${d.proposal.plan.to_value}` : ""}
                        </dd>
                      </>
                    ) : null}
                    <dt>Evidence</dt>
                    <dd className="mono small">{d.proposal.plan.evidence.join(", ") || "none"}</dd>
                    <dt>Rationale</dt>
                    <dd>{d.proposal.plan.rationale}</dd>
                    <dt>Idempotency key</dt>
                    <dd className="mono xs">{d.proposal.plan.idempotency_key}</dd>
                  </dl>
                </DetailCard>
              </div>
            ) : null}
            <p className="xs muted">{d.proposal.note}</p>
          </div>
        )}
      </Card>
    </>
  );
}
