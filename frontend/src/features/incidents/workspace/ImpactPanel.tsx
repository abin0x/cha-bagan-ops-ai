"use client";

import { DetailCard } from "@/components/ui/DetailCard";
import { Icon } from "@/components/ui/Icon";
import { burn, int, pct, pctOf, ratio, windowDhaka } from "@/lib/format";
import type { BurnDisposition, Impact, ScopedRow } from "@/lib/api/types";
import { useWorkspace } from "./context";
import { ImpactTrend } from "./ImpactTrend";
import styles from "./workspace.module.css";

const DISPOSITION: Record<BurnDisposition, { cls: string; text: string }> = {
  firing: { cls: "tag-red", text: "Firing" },
  clear: { cls: "tag-green", text: "Clear" },
  "short-only": { cls: "tag-amber", text: "Short window only — not firing" },
  "low-traffic": { cls: "tag-unknown", text: "Low traffic — not evaluated" },
  "insufficient-history": { cls: "tag-unknown", text: "Insufficient history" },
};

function EmphasisTag({ e }: { e?: "impact" | "neutral" | "healthy" }) {
  if (e === "impact") return <span className="tag tag-red">Customer impact</span>;
  if (e === "healthy") return <span className="tag tag-green">Within objective</span>;
  return <span className="tag tag-neutral">Context</span>;
}

export function ImpactPanel({ impact }: { impact: Impact }) {
  const { openEvidence } = useWorkspace();
  const w = windowDhaka(impact.window);
  const lva = impact.logical_vs_attempts;
  const scoped: { title: string; rows: ScopedRow[] }[] = [
    impact.merchants ? { title: "Merchants", rows: impact.merchants } : null,
    impact.routes ? { title: "Routes", rows: impact.routes } : null,
    impact.replicas ? { title: "Replicas", rows: impact.replicas } : null,
  ].filter((x): x is { title: string; rows: ScopedRow[] } => x !== null);

  return (
    <section className="panel" aria-labelledby="impact-h" data-testid="impact-panel">
      <div className="panel-head">
        <h2 id="impact-h">Customer impact</h2>
        <span className="small muted">
          {impact.journey} · window {w} · {impact.policy_version}
        </span>
      </div>
      <div className="panel-body stack">
        <p className={styles.lead} data-testid="impact-summary">
          {impact.summary}
        </p>

        <div className="table-wrap">
          <table className="table" data-testid="impact-measures">
            <caption className="visually-hidden">Measured counts with denominators for window {w}</caption>
            <thead>
              <tr>
                <th scope="col">Measure</th>
                <th scope="col" className="r">
                  Count
                </th>
                <th scope="col" className="r">
                  Of
                </th>
                <th scope="col" className="r">
                  Rate
                </th>
                <th scope="col">Meaning</th>
              </tr>
            </thead>
            <tbody>
              {impact.measures.map((m) => (
                <tr key={m.key} data-measure={m.key}>
                  <th scope="row">
                    {m.label}
                    {m.note ? <div className="xs muted">{m.note}</div> : null}
                  </th>
                  <td className="r num">
                    <strong>{int(m.numerator)}</strong>
                  </td>
                  <td className="r num">
                    {int(m.denominator)} {m.unit}
                  </td>
                  <td className="r num">{pct(m.numerator, m.denominator)}</td>
                  <td>
                    <EmphasisTag e={m.emphasis} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <ImpactTrend impact={impact} />

        <div className="detail-cards" data-testid="impact-details">
          <DetailCard
            title="Error budget"
            icon="gauge"
            value={impact.budget.remaining_fraction === null ? "unknown" : pctOf(impact.budget.remaining_fraction)}
            hint="remaining · SLO, users, history"
            testId="budget-card"
          >
            <dl className={styles.kv} data-testid="budget">
              <div>
                <dt>SLO</dt>
                <dd>
                  {pctOf(impact.slo.objective)} · {impact.slo.indicator}
                  {impact.slo.latency_threshold_ms ? ` · threshold ${impact.slo.latency_threshold_ms} ms` : ""}
                </dd>
              </div>
              <div>
                <dt>Error budget remaining</dt>
                <dd className="num">{impact.budget.remaining_fraction === null ? <span className="unknown">unknown</span> : pctOf(impact.budget.remaining_fraction)}</dd>
              </div>
              <div>
                <dt>Consumed by this incident</dt>
                <dd className="num">{impact.budget.consumed_this_incident === null ? <span className="unknown">unknown</span> : pctOf(impact.budget.consumed_this_incident)}</dd>
              </div>
              <div>
                <dt>History available</dt>
                <dd className="num">
                  {impact.budget.history_hours_available} h of {impact.budget.history_required_hours} h · {impact.budget.basis}
                </dd>
              </div>
              <div>
                <dt>Distinct users</dt>
                <dd>{impact.distinct_users.count === null ? <span className="unknown">not reported — {impact.distinct_users.coverage_note}</span> : int(impact.distinct_users.count)}</dd>
              </div>
            </dl>
          </DetailCard>
          <DetailCard title="Burn rate" icon="pulse" value={impact.burn_tiers[0] ? DISPOSITION[impact.burn_tiers[0].disposition].text : "—"} hint="tiers and what-if objectives" testId="burn-card">
            <h3 className={styles.h3}>Burn-rate tiers (both windows must qualify)</h3>
            <div className="table-wrap">
              <table className="table" data-testid="burn-tiers">
                <thead>
                  <tr>
                    <th scope="col">Tier</th>
                    <th scope="col">Long window</th>
                    <th scope="col">Short window</th>
                    <th scope="col" className="r">
                      Threshold
                    </th>
                    <th scope="col">Server disposition</th>
                    <th scope="col">Route</th>
                  </tr>
                </thead>
                <tbody>
                  {impact.burn_tiers.map((t) => (
                    <tr key={t.tier} data-tier={t.tier}>
                      <th scope="row">{t.tier}</th>
                      <td className="num">
                        {t.long.window}: <strong>{burn(t.long.burn)}</strong>
                        <div className="xs muted">
                          coverage {t.long.coverage === null ? "unknown" : pctOf(t.long.coverage)}
                          {t.long.basis ? ` · ${t.long.basis}` : ""}
                        </div>
                      </td>
                      <td className="num">
                        {t.short.window}: <strong>{burn(t.short.burn)}</strong>
                        <div className="xs muted">coverage {t.short.coverage === null ? "unknown" : pctOf(t.short.coverage)}</div>
                      </td>
                      <td className="r num">≥ {t.threshold}×</td>
                      <td>
                        <span className={`tag ${DISPOSITION[t.disposition].cls}`}>{DISPOSITION[t.disposition].text}</span>
                      </td>
                      <td className="small">{t.route === "page" ? "Page" : "Ticket"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {impact.objective_preview.length ? (
              <div data-testid="objective-preview">
                <h3 className={styles.h3}>What if the objective were different?</h3>
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">Objective</th>
                      <th scope="col" className="r">
                        Short-window burn
                      </th>
                      <th scope="col" className="r">
                        Hourly burn
                      </th>
                      <th scope="col">History basis</th>
                    </tr>
                  </thead>
                  <tbody>
                    {impact.objective_preview.map((p, i) => (
                      <tr key={i} className={p.active ? styles.activeRow : undefined}>
                        <th scope="row" className="num">
                          {pctOf(p.objective)} {p.active ? <span className="tag tag-neutral">current</span> : null}
                        </th>
                        <td className="r num">{burn(p.short_burn)}</td>
                        <td className="r num">{p.hourly_burn === null ? <span className="unknown">unknown</span> : burn(p.hourly_burn)}</td>
                        <td className="small">{p.hourly_basis}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </DetailCard>
          {lva ? (
            <DetailCard title="Retries" icon="refresh" value={int(lva.retries)} hint="attempts vs payments" testId="retries-card">
              <div className={styles.lva} data-testid="logical-vs-attempts">
                <div>
                  <span className="eyebrow">Logical payments (charged to SLO)</span>
                  <strong className="num">{ratio(lva.logical_failed, lva.logical_total)} failed</strong>
                  <span className="num small">{pct(lva.logical_failed, lva.logical_total)}</span>
                </div>
                <div>
                  <span className="eyebrow">Attempts incl. retries (not charged)</span>
                  <strong className="num">{ratio(lva.attempts_failed, lva.attempts_total)} failed</strong>
                  <span className="num small">{pct(lva.attempts_failed, lva.attempts_total)}</span>
                </div>
                <div>
                  <span className="eyebrow">Retries</span>
                  <strong className="num">{int(lva.retries)}</strong>
                  <span className="num small">{lva.attempts_per_failed_request != null ? `${burn(lva.attempts_per_failed_request).replace("×", "")} attempts per failed payment` : "—"}</span>
                </div>
                <div>
                  <span className="eyebrow">Fleet load amplification</span>
                  <strong className="num">{burn(lva.fleet_amplification).replace("×", "")}×</strong>
                  <span className="num small">
                    {int(lva.attempts_total)} attempts / {int(lva.logical_total)} payments
                  </span>
                </div>
              </div>
            </DetailCard>
          ) : null}
          <DetailCard title="Exclusions" icon="flag" value={impact.exclusions.length ? String(impact.exclusions.length) : "none"} hint="requests removed from the SLO" testId="exclusions-card">
            <div>
              <h3 className={styles.h3}>Exclusions</h3>
              {impact.exclusions.length === 0 ? (
                <p className="small muted">No exclusion removed a request in this window. Eligible equals raw.</p>
              ) : (
                <table className="table" data-testid="exclusions">
                  <thead>
                    <tr>
                      <th scope="col">Rule</th>
                      <th scope="col" className="r">
                        Removed
                      </th>
                      <th scope="col" className="r">
                        Failure rate with only this rule disabled
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {impact.exclusions.map((x) => (
                      <tr key={x.rule}>
                        <th scope="row">
                          <span className="mono">{x.rule}</span>
                          <div className="xs muted">{x.description}</div>
                        </th>
                        <td className="r num">{int(x.removed)}</td>
                        <td className="r num">
                          {pct(x.rate_without.numerator, x.rate_without.denominator)}
                          <div className="xs muted">{ratio(x.rate_without.numerator, x.rate_without.denominator)}</div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </DetailCard>
          {scoped.map((s) => (
            <DetailCard key={s.title} title={s.title} icon="list" value={String(s.rows.length)} hint="breakdown by status" testId={`${s.title.toLowerCase()}-card`}>
              <div>
                <h3 className={styles.h3}>{s.title}</h3>
                <table className="table" data-testid={`scoped-${s.title.toLowerCase()}`}>
                  <thead>
                    <tr>
                      <th scope="col">{s.title.slice(0, -1)}</th>
                      <th scope="col" className="r">
                        Failed
                      </th>
                      <th scope="col" className="r">
                        Rate
                      </th>
                      <th scope="col">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {s.rows.map((r) => (
                      <tr key={r.key} className={r.status === "impact" ? styles.impactRow : undefined}>
                        <th scope="row">
                          <span className="mono">{r.label}</span>
                          {r.evidence_id ? (
                            <>
                              {" "}
                              <button type="button" className="evidence-link" onClick={() => openEvidence(r.evidence_id!)}>
                                {r.evidence_id}
                              </button>
                            </>
                          ) : null}
                        </th>
                        <td className="r num">{r.metric ?? ratio(r.numerator, r.denominator)}</td>
                        <td className="r num">{r.metric ? (r.denominator ? `${int(r.denominator)} req` : "—") : pct(r.numerator, r.denominator)}</td>
                        <td>
                          {r.status === "impact" ? (
                            <span className="tag tag-red">
                              <Icon name="alert" size={11} />
                              Impacted
                            </span>
                          ) : r.status === "healthy" ? (
                            <span className="tag tag-green">Healthy</span>
                          ) : (
                            <span className="tag tag-unknown">Unknown</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </DetailCard>
          ))}
        </div>
      </div>
    </section>
  );
}
