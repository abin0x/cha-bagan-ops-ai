"use client";

import { ChartCard } from "@/components/charts/ChartCard";
import { TimeSeriesChart } from "@/components/charts/TimeSeriesChart";
import { Icon } from "@/components/ui/Icon";
import { Card, ui } from "@/components/ui/Page";
import { int, pctOf, timeDhaka, TZ_LABEL } from "@/lib/format";
import type { BackendSlo } from "@/lib/api/types";
import { AffectedSetCard } from "./AffectedSet";
import styles from "./slo.module.css";

const STATE = {
  firing: { label: "Firing", icon: "alert", color: "var(--status-critical)" },
  quiet: { label: "Quiet", icon: "check", color: "var(--status-good)" },
  no_data: { label: "No data", icon: "question", color: "var(--ink-3)" },
  undefined: { label: "Undefined (no budget)", icon: "question", color: "var(--ink-3)" },
} as const;

const SET_LABEL: Record<string, string> = { corrected: "Corrected (Section 17)", original: "Original statement" };

/**
 * Renders the Django SLO report as the backend computed it. The console only
 * formats: every number and every "×"/"%" text comes from the backend core.
 */
export function BackendSloView({ r, datasets, objectiveInput, asOfInput }: { r: BackendSlo; datasets: string[]; objectiveInput: string; asOfInput: string }) {
  const groups = new Map<string, string[]>();
  for (const id of datasets) {
    const set = id.split("/")[0] ?? id;
    groups.set(set, [...(groups.get(set) ?? []), id]);
  }
  const firing = r.ladder.firing;
  // Older backends had no alert block: any firing tier then meant a page.
  const alert = r.ladder.alert ?? { route: firing.length ? "page" : "none", page_tiers: firing, ticket_tiers: [], undecided_tiers: [], text: firing.length ? "Page" : "No tier is firing" };
  const route = alert.route;
  const tiersTotal = r.ladder.tiers.length;
  const whatIf = objectiveInput !== "" || asOfInput !== "";
  // The tier whose action is page: its threshold and its two windows are what the decision turns on.
  const pager = r.ladder.tiers.find((x) => x.action === "page");

  return (
    <>
      <form className={`${ui.toolbar} ${styles.backendForm}`} method="get" action="/slo" aria-label="Evaluate a dataset" data-testid="backend-form">
        <label className={styles.field}>
          <span className="xs muted">Dataset</span>
          <select className="select" name="dataset" defaultValue={r.dataset_id} data-testid="backend-dataset">
            {[...groups.entries()].map(([set, ids]) => (
              <optgroup key={set} label={SET_LABEL[set] ?? set}>
                {ids.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
        <label className={styles.field}>
          <span className="xs muted">What-if objective</span>
          <input className="input" name="objective" inputMode="decimal" placeholder={`configured ${r.objective_text}`} defaultValue={objectiveInput} pattern="0?\.[0-9]+|1" title="A fraction above 0 and at most 1, e.g. 0.99" data-testid="backend-objective" />
        </label>
        <label className={styles.field}>
          <span className="xs muted">As of (ISO, with offset)</span>
          <input className="input" name="as_of" placeholder={r.window.end} defaultValue={asOfInput} data-testid="backend-asof" />
        </label>
        <button type="submit" className="btn btn-primary" data-testid="backend-apply">
          Evaluate
        </button>
        {whatIf ? (
          <a className="btn" href={`/slo?dataset=${encodeURIComponent(r.dataset_id)}`}>
            Reset
          </a>
        ) : null}
      </form>

      <section className={ui.glance} aria-label="Summary" data-testid="backend-glance">
        <div className={ui.step}>
          <span className={ui.stepLabel}><b>1</b> The promise</span>
          <p className={ui.stepMain}>{r.objective_text} of requests must succeed</p>
          <p className="small muted">
            Allowed to fail (the error budget): {r.budget_text}. Measured at {r.measured_at} for <span className="mono">{r.service}</span>.
            {r.error_budget?.status === "ok" ? ` ${r.error_budget.remaining_text} of the ${r.error_budget.window} budget is left.` : ""}
          </p>
        </div>
        <div className={ui.step}>
          <span className={ui.stepLabel}><b>2</b> What is happening</span>
          <p className={ui.stepMain}>
            {r.indicator.error_rate_text} are failing · {r.indicator.burn.text} the allowed rate
          </p>
          <p className="small muted">
            {int(r.indicator.errors)} of {int(r.indicator.valid)} counted requests failed. {int(r.indicator.excluded)} left out by the exclusion rules below.
          </p>
        </div>
        <div className={ui.step}>
          <span className={ui.stepLabel}><b>3</b> The decision</span>
          <p className={ui.stepMain}>
            {route === "page" ? "Page: someone is called now" : route === "ticket" ? "Ticket: recorded, nobody is called" : "No alert"}
          </p>
          <p className="small muted">
            {pager
              ? `A page needs ${pager.factor_text} or more on both windows of tier ${pager.tier}. Now: ${pager.long.length} ${pager.long.decisive.text}, ${pager.short.length} ${pager.short.decisive.text}.`
              : alert.text}
          </p>
        </div>
      </section>

      <div className={`${styles.hero} ${r.error_budget ? styles.heroFive : ""}`}>
        <section className={styles.heroCard} data-testid="backend-indicator">
          <span className={styles.heroLabel}>Error rate after exclusions · {r.measured_at}</span>
          <span className={styles.heroValue}>{r.indicator.error_rate_text}</span>
          <span className={styles.heroFoot}>
            {int(r.indicator.errors)} failed of {int(r.indicator.valid)} valid requests · {int(r.indicator.excluded)} excluded
          </span>
          <span className={styles.heroFoot}>
            Raw: {r.raw.error_rate_text} ({int(r.raw.errors)} of {int(r.raw.requests)}){r.raw.unclassified ? ` · ${int(r.raw.unclassified)} unclassified` : ""}
          </span>
        </section>
        <section className={styles.heroCard}>
          <span className={styles.heroLabel}>Burn rate</span>
          <span className={styles.heroValueSm} data-testid="backend-burn">
            {r.indicator.burn.text}
          </span>
          <span className={styles.heroFoot}>Error rate ÷ budget {r.budget_text}. The page decision comes from the ladder below.</span>
        </section>
        {r.error_budget ? (
          <section className={styles.heroCard} data-testid="backend-budget" data-exhausted={r.error_budget.exhausted ? "yes" : "no"}>
            <span className={styles.heroLabel}>{r.error_budget.window} error budget left</span>
            <span className={styles.heroValueSm} data-testid="backend-budget-left">
              {r.error_budget.remaining_text}
            </span>
            <span className={styles.heroFoot}>
              {r.error_budget.status === "ok" ? `${r.error_budget.spent_text} spent in these ${r.error_budget.observed} · ${r.error_budget.time_left_text}` : r.error_budget.time_left_text}
            </span>
            <span className={styles.heroFoot}>Spent before the telemetry: {r.error_budget.opening_spent_text} (declared in slo.yaml, not measured)</span>
          </section>
        ) : null}
        <section className={styles.heroCard}>
          <span className={styles.heroLabel}>Objective · {r.service}</span>
          <span className={styles.heroValueSm} data-testid="backend-objective-text">
            {r.objective_text}
          </span>
          <span className={styles.heroFoot}>{objectiveInput ? "What-if: the stored telemetry evaluated again, nothing ingested." : "From backend/config/slo.yaml."}</span>
        </section>
        <section className={styles.heroCard}>
          <span className={styles.heroLabel}>Tiers firing</span>
          <span className={styles.heroValueSm} data-testid="backend-firing">
            {firing.length} of {tiersTotal}
          </span>
          <span className={styles.heroFoot}>
            Decision at {timeDhaka(r.decision_time, true)} {TZ_LABEL}
            {r.time_base ? ` · clock skew ${r.time_base.skew_seconds}s` : ""}
          </span>
        </section>
      </div>

      <div
        className={`${styles.decision} ${route === "page" ? styles.decisionPage : route === "ticket" ? styles.decisionTicket : ""}`}
        role="status"
        data-route={route}
        data-testid="backend-decision"
      >
        <Icon name={route === "none" ? "check" : "alert"} size={16} />
        <span>
          <strong>
            {route === "page"
              ? `Page · tier ${alert.page_tiers.join(", ")}`
              : route === "ticket"
                ? `Ticket · tier ${alert.ticket_tiers.join(", ")} (nobody is paged)`
                : "No tier firing"}
          </strong>
          {route === "page" && alert.ticket_tiers.length ? ` · ticket also for tier ${alert.ticket_tiers.join(", ")}` : ""}
          {alert.undecided_tiers.length ? ` · undecided: tier ${alert.undecided_tiers.join(", ")}` : ""}
          <span className={styles.basis}>
            {alert.text}. Long windows read as “{r.ladder.long_window_history_text}” (comparator {r.ladder.comparison}).
          </span>
        </span>
      </div>

      {r.affected ? <AffectedSetCard a={r.affected} testId="backend-affected" /> : null}

      <Card title="Exclusions" subtitle="What each rule takes out of the indicator, and the indicator with that rule alone switched off." flush testId="backend-exclusions">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Rule</th>
                <th scope="col">State</th>
                <th scope="col" className="r">Matched</th>
                <th scope="col" className="r">Removed (failed)</th>
                <th scope="col" className="r">Only this rule</th>
                <th scope="col" className="r">Without it</th>
              </tr>
            </thead>
            <tbody>
              {r.exclusions.map((e) => (
                <tr key={e.rule} data-rule={e.rule}>
                  <th scope="row">
                    <div className="mono small">{e.rule}</div>
                    <div className="xs muted mono">{e.condition}</div>
                  </th>
                  <td>{e.enabled ? <span className="tag tag-green">Applied</span> : <span className="tag tag-unknown">Disabled</span>}</td>
                  <td className="r num">{int(e.matched)}</td>
                  <td className="r num" data-testid={`backend-removed-${e.rule}`}>
                    {int(e.removed)} <span className="muted">({int(e.removed_errors)})</span>
                  </td>
                  <td className="r num">{int(e.removed_only_by_this)}</td>
                  <td className="r num">
                    {e.without.error_rate_text}
                    <div className="xs muted">burn {e.without.burn.text}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Card title="Burn-rate ladder" subtitle="Each tier is judged on its own long and short window. Coverage shows how much of a window the telemetry spans; both readings of the uncovered part are shown." flush testId="backend-ladder">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Tier</th>
                <th scope="col" className="r">Factor</th>
                <th scope="col" className="r">Long window</th>
                <th scope="col" className="r">Short window</th>
                <th scope="col">State</th>
                <th scope="col">Action</th>
              </tr>
            </thead>
            <tbody>
              {r.ladder.tiers.map((t) => {
                const st = STATE[t.state];
                return (
                  <tr key={t.tier} data-tier={t.tier} data-state={t.state}>
                    <th scope="row">Tier {t.tier}</th>
                    <td className="r num">{t.factor_text}</td>
                    {[t.long, t.short].map((w, k) => (
                      <td key={k} className="r num">
                        {w.length}: <strong>{w.decisive.text}</strong>
                        <span className={styles.basis}>
                          coverage {w.coverage_text} · observed {w.burn_observed_text} · clean prior {w.burn_clean_prior_text}
                        </span>
                      </td>
                    ))}
                    <td>
                      <span className={styles.ladderStatus}>
                        <Icon name={st.icon} size={13} style={{ color: st.color }} />
                        {st.label}
                      </span>
                    </td>
                    <td>
                      <span className={`tag ${t.action === "page" ? "tag-red" : "tag-amber"}`}>{t.action}</span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      <ChartCard
        title="Error rate per minute (after exclusions)"
        subtitle={`${timeDhaka(r.window.start, false)}–${timeDhaka(r.window.end, false)} ${TZ_LABEL} · computed by the backend`}
        testId="backend-timeline"
        table={{
          caption: "Error rate per minute",
          columns: ["Minute", "Valid", "Failed", "Excluded", "Error rate", "Burn"],
          numeric: [false, true, true, true, true, true],
          rows: r.timeline.map((b) => [b.label, b.valid, b.errors, b.excluded, b.error_rate_text, b.burn.text]),
        }}
      >
        <TimeSeriesChart
          points={r.timeline.map((b) => ({ t: b.start, covered: true, values: { err: b.error_rate } }))}
          series={[{ key: "err", label: "Error rate", color: "var(--series-1)", area: true }]}
          format={(v) => pctOf(v)}
          bucketMs={60_000}
          ariaLabel="Error rate per minute after exclusions"
          height={220}
        />
      </ChartCard>
    </>
  );
}
