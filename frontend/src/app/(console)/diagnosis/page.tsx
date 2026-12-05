import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";
import { chooseDataset, DatasetPicker } from "@/components/filters/DatasetPicker";
import { EmptyState, ReadFailure } from "@/components/feedback/StateMessage";
import { Icon } from "@/components/ui/Icon";
import { Diff, PageHeader } from "@/components/ui/Page";
import { AffectedSetCard, budgetLine } from "@/features/slo/AffectedSet";
import styles from "@/features/diagnosis/diagnosis.module.css";
import { getBackendDiagnosis, getSession } from "@/lib/api/server";
import { dateTimeDhaka, int } from "@/lib/format";
import type { BackendDiagnosis, BackendSafety, EvidenceRef, FieldDelta, SafetyGuard } from "@/lib/api/types";

export const metadata: Metadata = { title: "Investigation" };

type Tone = "red" | "amber" | "green" | "unknown" | "neutral";

const CONFIDENCE = {
  established: { tag: "tag-green", note: "metric, log and trace agree" },
  probable: { tag: "tag-green", note: "two independent kinds of evidence agree" },
  possible: { tag: "tag-amber", note: "one kind of evidence; consistent, not established" },
  unknown: { tag: "tag-unknown", note: "the evidence does not decide" },
} as const;

const STATUS: Record<string, { label: string; tone: Tone }> = {
  ATTRIBUTED: { label: "Attributed", tone: "green" },
  NEEDS_REVIEW: { label: "Needs review", tone: "amber" },
  UNATTRIBUTED: { label: "Unattributed", tone: "amber" },
  NO_FAILURE: { label: "No failure", tone: "green" },
  WITHIN_OBJECTIVE: { label: "Within objective", tone: "green" },
};

/** What each guard asks. Order and outcomes come from the backend; this is only the question. */
const GUARDS: Record<string, { name: string; asks: string }> = {
  rollback_target: { name: "Rollback target", asks: "Is every value the action restores a legal, known-good value?" },
  human_recency: { name: "Human recency", asks: "Did a person change this target recently?" },
  emergency: { name: "Emergency change", asks: "Would it undo a declared emergency fix?" },
  self_heal: { name: "Controller ownership", asks: "Will a controller put the old state back?" },
  sync_window: { name: "Sync window", asks: "Is a GitOps sync window in force?" },
  idempotency: { name: "Idempotency", asks: "Has this exact plan already been applied?" },
  blast_radius: { name: "Blast radius", asks: "Does it stay inside the allowed scope?" },
  autonomy: { name: "Autonomy level", asks: "May the agent act at this level? Kill switch?" },
  approval: { name: "Human approval", asks: "Has a named human with the right role approved?" },
};

const OUTCOME_TAG: Record<string, string> = { pass: "tag-green", hold: "tag-amber", refuse: "tag-red" };

const NEXT: Record<string, { text: string; tone: Tone }> = {
  AWAITING_APPROVAL: { text: "Waiting for a named human to approve", tone: "amber" },
  ESCALATED: { text: "Escalated: a human incident commander owns recovery", tone: "red" },
  NEEDS_REVIEW: { text: "A human must review: the cause is not established", tone: "amber" },
};

const tab = (kind: string) => (kind.startsWith("log") ? "logs" : kind.startsWith("span") || kind.startsWith("trace") ? "traces" : kind.startsWith("metric") ? "metrics" : "requests");

export default async function InvestigationPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const choice = await chooseDataset(await searchParams);
  const [r, session] = await Promise.all([choice.dataset ? getBackendDiagnosis(choice.dataset) : Promise.resolve(null), getSession()]);
  const demo = session.ok && session.data.demo;
  return (
    <div className="stack" style={{ gap: 16 }} data-testid="diagnosis-page">
      <PageHeader
        title="Investigation"
        description="One dataset, read in order: is the SLO burning, who is hurt, what the platform read, which change it blames and why, what the safety chain allows, and who decides."
        endpoints={["GET /api/datasets/{set}/{name}/diagnosis"]}
      />
      <DatasetPicker action="/diagnosis" choice={choice} />
      {!r ? (
        <EmptyState title="The backend lists no dataset." />
      ) : r.ok ? (
        <Investigation d={r.data} demo={demo} />
      ) : (
        <ReadFailure result={r} what={`diagnosis for ${choice.dataset}`} />
      )}
    </div>
  );
}

/* ------------------------------------------------------------------------------------------ */

function Investigation({ d, demo }: { d: BackendDiagnosis; demo: boolean }) {
  const a = d.attribution;
  const s = d.safety;
  const status = STATUS[a.status] ?? { label: a.status, tone: "neutral" as Tone };
  const incident = d.incident ?? !(a.status === "NO_FAILURE" || a.status === "WITHIN_OBJECTIVE");
  const detectTone: Tone = d.alert.route === "page" ? "red" : d.alert.route === "ticket" ? "amber" : "green";
  const evidenceCount = a.evidence.length;
  const kinds = new Set(a.evidence.map((e) => e.kind)).size;
  const safetyTone: Tone = !s ? "unknown" : s.outcome === "refuse" ? "red" : s.outcome === "hold" ? "amber" : s.outcome === "proceed" ? "green" : "neutral";
  const next = s?.status ? NEXT[s.status] : undefined;
  const nextTone: Tone = next?.tone ?? (s?.outcome === "proceed" ? "green" : incident ? "amber" : "green");
  const nextText = next?.text ?? (!incident ? "Nothing to do: no incident" : s?.outcome === "proceed" ? "Guards pass at the configured level" : s?.reason ?? "See the safety chain");
  const verdictTone: Tone = !incident ? "green" : d.severity.level === "SEV-1" ? "red" : "amber";

  const rail: { id: string; title: string; value: string; tone: Tone }[] = [
    { id: "detect", title: "Detect", value: d.firing_tiers?.length ? `${d.alert.route} · tier ${d.firing_tiers.join(", ")} firing` : `${d.alert.route === "none" ? "no alert" : d.alert.route} · ${d.indicator.burn.text} burn`, tone: detectTone },
    { id: "impact", title: "Impact", value: `${int(d.indicator.errors)} of ${int(d.indicator.valid)} failed`, tone: d.indicator.errors ? detectTone : "green" },
    { id: "evidence", title: "Evidence", value: evidenceCount ? `${evidenceCount} items · ${kinds} kinds` : "none cited", tone: evidenceCount ? "neutral" : "unknown" },
    { id: "cause", title: "Cause", value: a.cause ? a.cause.object : status.label, tone: a.cause ? "neutral" : status.tone },
    { id: "safety", title: "Safety", value: !s ? "not in response" : s.applicable ? (s.deciding_guard ? `${s.outcome} at ${GUARDS[s.deciding_guard]?.name ?? s.deciding_guard}` : s.outcome) : "not applicable", tone: safetyTone },
    { id: "decide", title: "Decide", value: nextText, tone: nextTone },
  ];

  return (
    <>
      <section className={styles.verdict} data-tone={verdictTone} aria-label="Verdict" data-testid="verdict">
        <div className={styles.verdictText}>
          <p className={styles.verdictLine}>{headline(d)}</p>
          <div className={styles.verdictMeta}>
            <span className="mono">{d.dataset_id}</span>
            <span>
              <Icon name="clock" size={12} />
              decided at {dateTimeDhaka(d.decision_time, true)}
            </span>
            <span>
              <span className={`tag ${toneTag(status.tone)}`}>{status.label}</span>
              <span className={`tag ${CONFIDENCE[a.confidence]?.tag ?? "tag-unknown"}`}>confidence: {a.confidence}</span>
            </span>
          </div>
        </div>
        <div className={styles.verdictNext}>
          <span className={styles.eyebrowSm}>Next</span>
          <strong data-testid="verdict-next">{nextText}</strong>
          {s?.status ? <span className={`tag ${toneTag(nextTone)}`}>{s.status}</span> : null}
        </div>
      </section>

      <nav aria-label="Investigation stages">
        <ol className={styles.rail}>
          {rail.map((x, i) => (
            <li key={x.id}>
              <a href={`#${x.id}`}>
                <span className={styles.railTop}>
                  <span className={`dot ${dotTone(x.tone)}`} aria-hidden="true" />
                  {i + 1} · {x.title}
                </span>
                <span className={styles.railValue} title={x.value}>{x.value}</span>
              </a>
            </li>
          ))}
        </ol>
      </nav>

      <Detect d={d} tone={detectTone} />
      <Impact d={d} tone={rail[1]!.tone} />
      <Evidence d={d} />
      <Cause d={d} tone={status.tone} />
      <Safety s={s} dataset={d.dataset_id} tone={safetyTone} />
      <Decide d={d} demo={demo} tone={nextTone} nextText={nextText} />
    </>
  );
}

function headline(d: BackendDiagnosis): string {
  const a = d.attribution;
  const sev = d.severity.level;
  if (!sev) return d.severity.reasons[0] ? cap(d.severity.reasons[0]) : "No incident.";
  const who = `${d.indicator.error_rate_text} of requests failing (${d.indicator.burn.text} burn over the dataset window)`;
  if (a.cause) {
    const fields = a.cause.fields.length;
    return `${sev}: ${who}. Cause: ${fields ? `${fields} field change${fields === 1 ? "" : "s"} on ` : ""}${a.cause.object}, through ${a.cause.mechanism.replaceAll("_", " ")}.`;
  }
  return `${sev}: ${who}. ${a.status === "NEEDS_REVIEW" ? "The cause is not established; a human must review." : "No single change is named."}`;
}

const cap = (t: string) => t.charAt(0).toUpperCase() + t.slice(1);
const toneTag = (t: Tone) => (t === "red" ? "tag-red" : t === "amber" ? "tag-amber" : t === "green" ? "tag-green" : t === "unknown" ? "tag-unknown" : "tag-neutral");
const dotTone = (t: Tone) => (t === "red" ? "dot-red" : t === "amber" ? "dot-amber" : t === "green" ? "dot-green" : t === "unknown" ? "dot-unknown" : "");

function Stage({ n, id, title, question, tone, aside, children, testId }: { n: number; id: string; title: string; question: string; tone: Tone; aside?: ReactNode; children: ReactNode; testId?: string }) {
  return (
    <section id={id} className={styles.stage} aria-labelledby={`${id}-h`} data-testid={testId}>
      <header className={styles.stageHead}>
        <span className={styles.num} data-tone={tone} aria-hidden="true">{n}</span>
        <div>
          <h2 id={`${id}-h`}>{title}</h2>
          <p>{question}</p>
        </div>
        {aside ? <div className={styles.stageHeadAside}>{aside}</div> : null}
      </header>
      <div className={styles.stageBody}>{children}</div>
    </section>
  );
}

/* ---------- 1. Detect ---------- */

function Detect({ d, tone }: { d: BackendDiagnosis; tone: Tone }) {
  const sevTone = d.severity.level === "SEV-1" ? styles.sev1 : d.severity.level === "SEV-2" ? styles.sev2 : d.severity.level ? styles.sev3 : styles.sevNone;
  const firing = new Set(d.firing_tiers ?? []);
  return (
    <Stage
      n={1}
      id="detect"
      title="Detect"
      question="Is the SLO really burning, and how loudly should it alert?"
      tone={tone}
      aside={
        <Link href={`/slo?dataset=${encodeURIComponent(d.dataset_id)}`} className="btn btn-sm">
          Full burn-rate ladder
          <Icon name="chevronRight" size={12} />
        </Link>
      }
    >
      <div className={styles.detect}>
        <section className={`${styles.sev} ${sevTone}`} data-testid="diag-severity" data-level={d.severity.level ?? "none"}>
          <span className={styles.label}>Severity</span>
          <strong className={styles.level}>{d.severity.level ?? "None"}</strong>
          <ul className={styles.reasons}>
            {d.severity.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
          {d.severity.unattributed ? <span className="tag tag-amber" style={{ alignSelf: "flex-start" }}>cause not established</span> : null}
        </section>
        <section className={styles.fact} data-testid="diag-alert" data-route={d.alert.route}>
          <span className={styles.label}>Alert route</span>
          <strong className={styles.value}>{d.alert.route === "none" ? "None" : d.alert.route === "page" ? "Page" : "Ticket"}</strong>
          <span className="xs muted">{d.alert.text}</span>
        </section>
        <section className={styles.fact}>
          <span className={styles.label}>Error rate</span>
          <strong className={styles.value} data-testid="diag-error-rate">{d.indicator.error_rate_text}</strong>
          <span className="xs muted">
            {int(d.indicator.errors)} of {int(d.indicator.valid)} valid requests · {int(d.indicator.excluded)} excluded
          </span>
        </section>
        <section className={styles.fact}>
          <span className={styles.label}>Burn rate</span>
          <strong className={styles.value} data-testid="diag-burn">{d.indicator.burn.text}</strong>
          <span className="xs muted">over the whole dataset window; each tier below is judged on its own windows</span>
        </section>
      </div>
      {d.firing_tiers ? (
        <div>
          <h3 className={styles.h3}>Multi-window ladder: a tier fires only when its long and short windows both reach the factor</h3>
          <div className={styles.tiers} data-testid="diag-tiers">
            {[1, 2, 3, 4].map((t) => (
              <span key={t} className={styles.tier} data-firing={firing.has(t)}>
                <span className={`dot ${firing.has(t) ? "dot-red" : ""}`} aria-hidden="true" />
                Tier {t} {firing.has(t) ? "firing" : "quiet"}
              </span>
            ))}
            <span className="xs muted">Tiers 1–2 page, 3–4 open a ticket (backend/config/slo.yaml).</span>
          </div>
        </div>
      ) : null}
      {d.indicator_notes?.length ? (
        <ul className={styles.list}>
          {d.indicator_notes.map((n) => (
            <li key={n} className="small muted">{n}</li>
          ))}
        </ul>
      ) : null}
    </Stage>
  );
}

/* ---------- 2. Impact ---------- */

function Impact({ d, tone }: { d: BackendDiagnosis; tone: Tone }) {
  const amp = d.amplification;
  const br = d.attribution.blast_radius;
  return (
    <Stage n={2} id="impact" title="Impact" question="Who is affected, and did retries multiply the load?" tone={tone} testId="diag-amplification">
      <div className={styles.grid3}>
        <div className="panel" style={{ padding: "12px 14px", background: "var(--surface-2)" }}>
          <span className={styles.label}>Failed-attempt rate</span>
          <div className={styles.value} data-testid="amp-failed-rate">{amp.failed_attempt_rate_text}</div>
          <span className="xs muted">
            {int(amp.counters.failed_attempts)} failed of {int(amp.counters.attempts)} attempts
          </span>
        </div>
        <div className="panel" style={{ padding: "12px 14px", background: "var(--surface-2)" }}>
          <span className={styles.label}>Attempts per failed request</span>
          <div className={styles.value} data-testid="amp-per-failed">{amp.attempts_per_failed_request === null ? "undefined" : amp.attempts_per_failed_request}</div>
          <span className="xs muted">
            {int(amp.counters.failed_first_attempts)} failed first attempts · {int(amp.counters.retries)} retries
          </span>
        </div>
        <div className="panel" style={{ padding: "12px 14px", background: "var(--surface-2)" }}>
          <span className={styles.label}>Load amplification</span>
          <div className={styles.value} data-testid="amp-load">{amp.load_amplification_text}</div>
          <span className="xs muted">
            {int(amp.counters.attempts)} attempts for {int(amp.counters.first_attempts)} first attempts
          </span>
        </div>
      </div>
      <dl className={styles.kv}>
        <dt>Blast radius</dt>
        <dd>{br ? `${int(br.affected)} of ${int(br.total)} ${br.unit}` : <span className="unknown">not established by this dataset</span>}</dd>
        {d.error_budget ? (
          <>
            <dt>Error budget</dt>
            <dd data-testid="diag-budget">{budgetLine(d.error_budget)}</dd>
          </>
        ) : null}
        {d.latency ? (
          <>
            <dt>Latency</dt>
            <dd>
              {d.latency.slow_share_text} of {int(d.latency.requests)} requests slower than {d.latency.threshold_ms} ms (objective {d.latency.objective_text}) · {d.latency.alert.text}
            </dd>
          </>
        ) : null}
      </dl>
      {d.affected ? <AffectedSetCard a={d.affected} testId="diag-affected" /> : null}
    </Stage>
  );
}

/* ---------- 3. Evidence ---------- */

function RefLink({ e, dataset }: { e: EvidenceRef; dataset: string }) {
  const ds = encodeURIComponent(e.dataset_id || dataset);
  const href = e.kind === "change" ? `/revisions?dataset=${ds}` : `/observations?dataset=${ds}&tab=${tab(e.kind)}&id=${encodeURIComponent(e.id)}`;
  return (
    <Link href={href} className={styles.ref} title={`${e.kind} ${e.id}`}>
      {e.id}
    </Link>
  );
}

function Evidence({ d }: { d: BackendDiagnosis }) {
  const a = d.attribution;
  const groups: { kind: string; label: string }[] = [
    { kind: "metric", label: "Metrics" },
    { kind: "log", label: "Logs" },
    { kind: "trace", label: "Traces" },
    { kind: "change", label: "Changes" },
  ];
  const untrusted = a.untrusted_instructions ?? [];
  return (
    <Stage
      n={3}
      id="evidence"
      title="Evidence"
      question="What did the platform read, and what could it not see?"
      tone={a.evidence.length ? "neutral" : "unknown"}
      aside={<span className="xs muted">Sources searched: {a.sources_searched.length ? a.sources_searched.join(", ") : "none listed"}</span>}
    >
      <div className={styles.evGroups}>
        {groups.map((g) => {
          const items = a.evidence.filter((e) => e.kind === g.kind || (g.kind === "trace" && e.kind === "span"));
          return (
            <div key={g.kind} className={styles.evGroup}>
              <div className={styles.evGroupHead}>
                <span>{g.label}</span>
                <span>{items.length}</span>
              </div>
              {items.length ? (
                <span className={styles.refs}>
                  {items.map((e) => (
                    <RefLink key={e.id} e={e} dataset={d.dataset_id} />
                  ))}
                </span>
              ) : (
                <span className="xs muted">none cited</span>
              )}
            </div>
          );
        })}
      </div>

      {a.mechanisms.length ? (
        <div>
          <h3 className={styles.h3}>Mechanisms seen in the telemetry</h3>
          <ul className={styles.plain}>
            {a.mechanisms.map((m) => (
              <li key={m.id} className={styles.mech}>
                <span className={styles.mechName}>{m.id}</span>
                <span className="row" style={{ gap: 6 }}>
                  <span className={`tag ${m.role === "cause" ? "tag-info" : "tag-neutral"}`}>{m.role}</span>
                  <span className="tag tag-neutral">{m.kind}</span>
                  {m.ongoing ? <span className="tag tag-red">ongoing</span> : null}
                </span>
                <span className={styles.mechMeta}>
                  {m.failing?.length ? <>failing: <span className="mono">{m.failing.join(", ")}</span> · </> : null}
                  {m.first_seen ? <>first seen {dateTimeDhaka(m.first_seen, true)} · </> : null}
                  {m.evidence.length} evidence item{m.evidence.length === 1 ? "" : "s"}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {untrusted.length ? (
        <div className="callout callout-red small" data-testid="attr-untrusted">
          <strong>
            <Icon name="shield" size={13} /> {untrusted.length} piece{untrusted.length === 1 ? "" : "s"} of telemetry text read like instructions. Treated as data; nothing follows from them.
          </strong>
          <ul className={styles.plain} style={{ marginTop: 8 }}>
            {untrusted.map((u) => (
              <li key={`${u.ref.id}-${u.where}`}>
                <span className="mono xs">{u.ref.id}</span> <span className="xs muted">in {u.where}</span>
                <blockquote className={styles.quote}>{u.excerpt}</blockquote>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {a.gaps.length || a.question ? (
        <div className="callout callout-unknown small" data-testid="attr-gaps">
          {a.gaps.length ? (
            <>
              <strong>What the evidence does not show</strong>
              <ul className={styles.list} style={{ marginTop: 4 }}>
                {a.gaps.map((g) => (
                  <li key={g}>{g}</li>
                ))}
              </ul>
            </>
          ) : null}
          {a.question ? (
            <p style={{ marginTop: 6 }}>
              <strong>Question for a human:</strong> {a.question}
            </p>
          ) : null}
        </div>
      ) : null}
    </Stage>
  );
}

/* ---------- 4. Cause ---------- */

function Deltas({ items, testId }: { items: FieldDelta[]; testId?: string }) {
  return (
    <div className="table-wrap" data-testid={testId} style={{ border: "1px solid var(--line)", borderRadius: "var(--r-md)" }}>
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Change</th>
            <th scope="col">Object and field</th>
            <th scope="col">Value</th>
            <th scope="col">Author</th>
            <th scope="col">Effective</th>
          </tr>
        </thead>
        <tbody>
          {items.map((f) => (
            <tr key={`${f.change_id}-${f.field}`}>
              <td className="small">
                <div className="mono">{f.change_id}</div>
                {f.commit_sha ? <div className="xs mono muted">commit {f.commit_sha}</div> : null}
              </td>
              <th scope="row" style={{ fontWeight: 400 }}>
                <div className="mono small">{f.object}</div>
                <div className="xs muted mono">{f.field}</div>
              </th>
              <td style={{ whiteSpace: "nowrap" }}>
                <Diff from={f.previous_value} to={f.current_value} />
              </td>
              <td className="small" style={{ overflowWrap: "anywhere" }}>{f.author ?? "unknown"}</td>
              <td className="xs muted" style={{ whiteSpace: "nowrap" }}>{dateTimeDhaka(f.effective_at, true)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Cause({ d, tone }: { d: BackendDiagnosis; tone: Tone }) {
  const a = d.attribution;
  const conf = CONFIDENCE[a.confidence] ?? CONFIDENCE.unknown;
  const status = STATUS[a.status] ?? { label: a.status, tone: "neutral" as Tone };
  return (
    <Stage
      n={4}
      id="cause"
      title="Cause"
      question="Which change, and why that one? Being recent is never enough: the field must produce the mechanism the telemetry shows."
      tone={a.cause ? "neutral" : tone}
      testId="diag-attribution"
      aside={
        <>
          <span className={`tag ${toneTag(status.tone)}`} data-testid="attr-status">{status.label}</span>
          <span className={`tag ${conf.tag}`} data-testid="attr-confidence" title={conf.note}>
            confidence: {a.confidence}
          </span>
        </>
      }
    >
      <p className="xs muted">Confidence is a class backed by the kinds of evidence ({conf.note}). No probability is given.</p>
      {a.cause ? (
        <div data-testid="attr-cause" className="stack" style={{ gap: 8 }}>
          <div>
            <p className={styles.summary}>
              <span className="mono">{a.cause.object}</span> · {a.cause.mechanism.replaceAll("_", " ")}
            </p>
            <p className="xs muted">
              {a.cause.kind} · {a.cause.summary}
              {a.cause.scope ? ` · scope ${a.cause.scope}` : ""}
            </p>
          </div>
          {a.cause.fields.length ? <Deltas items={a.cause.fields} testId="attr-fields" /> : null}
        </div>
      ) : (
        <p className="small muted" data-testid="attr-no-cause">
          No cause is named. {a.status === "NEEDS_REVIEW" ? "The platform asks a human instead of guessing." : null}
        </p>
      )}

      {a.amplifiers.length ? (
        <div>
          <h3 className={styles.h3}>Amplifiers (never named as the cause)</h3>
          <Deltas items={a.amplifiers} />
        </div>
      ) : null}

      <div className={styles.grid2}>
        <div>
          <h3 className={styles.h3}>Ruled out</h3>
          {a.ruled_out.length ? (
            <ul className={styles.plain} data-testid="attr-ruled-out">
              {a.ruled_out.map((x) => (
                <li key={x.change_id} className="small">
                  <span className="mono">{x.change_id}</span> <span className="muted">{x.reason}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="xs muted">No other candidate change.</p>
          )}
        </div>
        <dl className={styles.kv}>
          <dt>Earlier remediation</dt>
          <dd>
            {a.prior_remediation ? (
              <>
                {a.prior_remediation.action} on <span className="mono">{a.prior_remediation.target}</span>
                {a.prior_remediation.applied_value ? ` → ${a.prior_remediation.applied_value}` : ""} at {dateTimeDhaka(a.prior_remediation.at, true)}:{" "}
                <span className={`tag ${a.prior_remediation.outcome === "worse" ? "tag-red" : "tag-neutral"}`}>{a.prior_remediation.outcome}</span> (error rate {a.prior_remediation.error_rate_before_text} → {a.prior_remediation.error_rate_after_text})
              </>
            ) : (
              <span className="muted">none recorded</span>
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
              <span className="muted">not checked</span>
            )}
          </dd>
          <dt>Repeat allowed</dt>
          <dd>{a.repeat_allowed ? "yes" : "no: an earlier attempt did not recover the service"}</dd>
        </dl>
      </div>
      {a.notes?.length ? (
        <ul className={styles.list}>
          {a.notes.map((n) => (
            <li key={n} className="small muted">{n}</li>
          ))}
        </ul>
      ) : null}
    </Stage>
  );
}

/* ---------- 5. Safety chain ---------- */

function GuardRow({ g, deciding, pre, dataset }: { g: SafetyGuard; deciding: boolean; pre?: boolean; dataset: string }) {
  const meta = GUARDS[g.guard] ?? { name: g.guard, asks: "" };
  return (
    <li className={styles.guard} data-deciding={deciding} data-outcome={g.outcome} data-pre={pre ?? false} data-testid={`guard-${g.guard}`}>
      <span className={styles.gPos}>{pre ? "pre" : String(g.position ?? "").padStart(2, "0")}</span>
      <span className={styles.gName}>
        <strong>{meta.name}</strong>
        <span>{meta.asks}</span>
      </span>
      <span>
        <span className={`tag ${OUTCOME_TAG[g.outcome] ?? "tag-neutral"}`}>{g.outcome}</span>
      </span>
      <span className={styles.gReason}>
        <span>{g.reason}</span>
        {g.evidence.length || g.cleared_by || deciding ? (
          <span className={styles.gFoot}>
            {deciding ? <strong style={{ color: "var(--ink)" }}>Deciding guard</strong> : null}
            {g.cleared_by && g.outcome !== "pass" ? <span>cleared by: {g.cleared_by.replaceAll("_", " ")}</span> : null}
            {g.evidence.length ? (
              <span className={styles.refs}>
                {g.evidence.map((id) => (
                  <Link key={id} href={`/revisions?dataset=${encodeURIComponent(dataset)}`} className={styles.ref}>
                    {id}
                  </Link>
                ))}
              </span>
            ) : null}
          </span>
        ) : null}
      </span>
    </li>
  );
}

function Safety({ s, dataset, tone }: { s: BackendSafety | null | undefined; dataset: string; tone: Tone }) {
  const head = {
    n: 5,
    id: "safety",
    title: "Safety chain",
    question: "Before anything may run: a rollback-target check, then eight guards in a fixed order. All eight are recorded; the first that does not pass decides.",
    tone,
    testId: "diag-safety",
  };
  if (!s) {
    return (
      <Stage {...head}>
        <EmptyState title="This response carries no safety block." testId="safety-absent">
          The Django backend computes the safety chain for every diagnosis (<span className="mono">backend/config/safety.yaml</span>). The development API does not, and nothing is filled in here.
        </EmptyState>
      </Stage>
    );
  }
  if (!s.applicable) {
    return (
      <Stage {...head}>
        <p className="small" data-testid="safety-na">
          <span className="tag tag-neutral">not applicable</span> {s.reason}
        </p>
      </Stage>
    );
  }
  return (
    <Stage
      {...head}
      aside={
        <span className={`tag ${toneTag(tone)}`} data-testid="safety-outcome">
          {s.outcome}
          {s.status ? ` → ${s.status}` : ""}
        </span>
      }
    >
      {s.action ? (
        <div className={styles.action} data-testid="safety-action">
          <span>
            Action <b className="mono">{s.action.action}</b>
          </span>
          <span>
            on <b className="mono">{s.action.target}</b>
          </span>
          <span>
            needs <b>{s.action.level}</b> via {s.action.path}
          </span>
          {s.action.changes.map((c) => (
            <span key={c.field} className="xs">
              <span className="mono muted">{c.field.split(".").slice(-1)[0]}</span> → <b className="mono">{c.to_value ?? "∅"}</b>
              {c.undoes ? <span className="muted"> (undoes {c.undoes})</span> : null}
            </span>
          ))}
          {!s.action.offered ? <span className="tag tag-red">not offered as an option</span> : null}
        </div>
      ) : null}
      <ol className={styles.chain} data-testid="safety-chain">
        {s.rollback_target ? <GuardRow g={s.rollback_target} deciding={s.deciding_guard === "rollback_target"} pre dataset={dataset} /> : null}
        {s.chain_run
          ? s.guards.map((g) => <GuardRow key={g.guard} g={g} deciding={s.deciding_guard === g.guard} dataset={dataset} />)
          : null}
      </ol>
      {!s.chain_run ? <p className="xs muted">The chain did not run: the pre-check decided.</p> : null}
      <div className={styles.out}>
        <div className={styles.fact}>
          <span className={styles.label}>Outcome</span>
          <strong className={styles.valueSm}>{s.outcome}</strong>
          <span className="xs muted">{s.reason}</span>
        </div>
        <div className={styles.fact}>
          <span className={styles.label}>Lifecycle status</span>
          <strong className={`${styles.valueSm} mono`}>{s.status ?? "—"}</strong>
          <span className="xs muted">what follows this assessment</span>
        </div>
        <div className={styles.fact}>
          <span className={styles.label}>An execute command now gets</span>
          <strong className={`${styles.valueSm} mono`}>{s.error_code ? `409 ${s.error_code}` : "no refusal"}</strong>
          <span className="xs muted">the code a premature command is answered with</span>
        </div>
        <div className={styles.fact}>
          <span className={styles.label}>Autonomy</span>
          <strong className={styles.valueSm}>
            {s.autonomy?.level ?? "—"} <span className="xs muted">configured {s.autonomy?.configured_level ?? "—"}</span>
          </strong>
          <span className="xs muted">
            kill switch: {s.autonomy?.kill_switch === null || s.autonomy?.kill_switch === undefined ? <span className="unknown">state not readable</span> : s.autonomy.kill_switch ? "on (everything at L0)" : "off"}
          </span>
        </div>
      </div>
    </Stage>
  );
}

/* ---------- 6. Decide ---------- */

function Decide({ d, demo, tone, nextText }: { d: BackendDiagnosis; demo: boolean; tone: Tone; nextText: string }) {
  const p = d.proposal;
  return (
    <Stage
      n={6}
      id="decide"
      title="Proposal and human decision"
      question="What the reasoning adapter proposed, whether its output passed the check, and who signs off."
      tone={tone}
      testId="diag-proposal"
      aside={<span className="xs muted">{nextText}</span>}
    >
      {!p ? (
        <p className="small muted" data-testid="proposal-none">
          No proposal: the backend asks the adapter only when there is a failure with evidence.
        </p>
      ) : (
        <div className={styles.grid2}>
          <div className="stack" style={{ gap: 10 }}>
            <p className="small row" style={{ gap: 6 }}>
              Adapter <span className="mono">{p.adapter}</span>
              {p.available ? <span className="tag tag-green">available</span> : <span className="tag tag-amber">unavailable</span>}
              {p.accepted ? (
                <span className="tag tag-green">
                  <Icon name="check" size={11} />
                  passed the output check
                </span>
              ) : (
                <span className="tag tag-red">rejected by the output check</span>
              )}
            </p>
            {p.failure ? <p className="small muted">{p.failure}</p> : null}
            {p.violations.length ? (
              <ul className={styles.plain} data-testid="proposal-violations">
                {p.violations.map((v, i) => (
                  <li key={i} className="small">
                    <span className="tag tag-red">{v.layer}</span> <span className="mono">{v.code}</span> <span className="muted">{v.detail}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {p.plan ? (
              <dl className={styles.kv} data-testid="proposal-plan">
                <dt>Action</dt>
                <dd>
                  <span className="mono">{p.plan.action}</span> <span className="xs muted">({p.plan.ladder_level.replaceAll("_", " ")})</span>
                </dd>
                <dt>Target</dt>
                <dd className="mono">{p.plan.target}</dd>
                {p.plan.field ? (
                  <>
                    <dt>Set</dt>
                    <dd className="mono small">
                      {p.plan.field}
                      {p.plan.to_value ? ` → ${p.plan.to_value}` : ""}
                      {(p.plan.additional_changes ?? []).map((c) => (
                        <div key={c.field}>
                          {c.field}
                          {c.to_value ? ` → ${c.to_value}` : ""}
                        </div>
                      ))}
                    </dd>
                  </>
                ) : null}
                <dt>Rationale</dt>
                <dd>{p.plan.rationale}</dd>
                <dt>Cites</dt>
                <dd className="mono xs">{p.plan.evidence.join(", ") || "none"}</dd>
                <dt>Idempotency key</dt>
                <dd className="mono xs">{p.plan.idempotency_key}</dd>
              </dl>
            ) : null}
            <p className="xs muted">{p.note}</p>
          </div>
          <div className="stack" style={{ gap: 10 }}>
            <h3 className={styles.h3} style={{ margin: 0 }}>Three named human checkpoints</h3>
            <ol className={styles.steps} style={{ gridTemplateColumns: "minmax(0, 1fr)" }}>
              <li>
                <span className={styles.hcode}>H1 · review</span>
                <strong>An on-call SRE or scoped owner confirms, corrects or declines the finding</strong>
                <span>Only a reviewed finding reaches the Recovery Planner.</span>
              </li>
              <li>
                <span className={styles.hcode}>H2 · approve</span>
                <strong>A platform engineer approves the exact pull request: base, head and diff</strong>
                <span>The merge is conditional on that exact version. Controlled recovery is opt-in and covers corrected Case A.</span>
              </li>
              <li>
                <span className={styles.hcode}>H3 · close</span>
                <strong>The SRE closes only after five covered healthy minutes</strong>
                <span>Recovery is measured, never assumed from the merge.</span>
              </li>
            </ol>
            <div className="row">
              <a href="/operator" className="btn btn-primary btn-sm" data-testid="open-operator">
                Open the operator workspace
                <Icon name="external" size={12} />
              </a>
              {demo ? (
                <Link href="/incidents" className="btn btn-sm">
                  Simulated incident walkthrough
                </Link>
              ) : null}
            </div>
            <p className="xs muted">
              The signed-in Django workspace runs H1–H3 with named accounts. Nothing on this page executes.
              {demo ? " The incident walkthrough in this console runs on the demo API." : ""}
            </p>
          </div>
        </div>
      )}
    </Stage>
  );
}
