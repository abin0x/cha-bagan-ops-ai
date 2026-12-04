"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { ChartCard } from "@/components/charts/ChartCard";
import { TimeSeriesChart } from "@/components/charts/TimeSeriesChart";
import { Icon } from "@/components/Icon";
import { Time } from "@/components/Time";
import { Card, ui } from "@/components/ui/Page";
import { sendJson } from "@/lib/api/client";
import { burn, int, pctOf, timeDhaka, TZ_LABEL } from "@/lib/format";
import type { ScenarioRef, SloView } from "@/lib/api/types";
import styles from "./slo.module.css";

const STATUS = {
  firing: { label: "Firing", icon: "alert", color: "var(--status-critical)" },
  "short-only": { label: "Short window only", icon: "clock", color: "var(--status-warning)" },
  clear: { label: "Clear", icon: "check", color: "var(--status-good)" },
  "insufficient-history": { label: "Insufficient history", icon: "question", color: "var(--ink-3)" },
} as const;
const BASIS: Record<string, string> = { measured: "measured", "declared-history": "with declared healthy history", "insufficient-history": "needs history beyond the 5-minute fixture" };

export function SloWorkbench({ s, scenarios, declared }: { s: SloView; scenarios: ScenarioRef[]; declared: boolean }) {
  const href = (o: { scenario?: string; declared?: boolean }) => {
    const p = new URLSearchParams();
    p.set("scenario", o.scenario ?? s.scenario.id);
    if (o.declared ?? declared) p.set("history", "declared");
    return `/slo?${p.toString()}`;
  };
  const objective = s.config.objective;
  return (
    <>
      <div className={ui.toolbar} role="toolbar" aria-label="SLO data">
        <span className="small muted">Stored data</span>
        <div className={ui.seg} role="group" aria-label="Scenario">
          {scenarios.map((x) => (
            <Link key={x.id} href={href({ scenario: x.id })} aria-current={x.id === s.scenario.id ? "page" : undefined} title={x.title} data-testid={`scenario-${x.id}`}>
              {x.id}
            </Link>
          ))}
        </div>
        <div className={ui.seg} role="group" aria-label="Long-window history">
          <Link href={href({ declared: false })} aria-current={!declared ? "page" : undefined}>Fixture only</Link>
          <Link href={href({ declared: true })} aria-current={declared ? "page" : undefined} data-testid="declared-history">Declared healthy history</Link>
        </div>
        <span className="small"><strong>{s.scenario.id}</strong> · {s.scenario.title} · {int(s.scenario.rows)} observations · {s.scenario.reading}</span>
      </div>

      <div className={styles.hero}>
        <section className={styles.heroCard} data-testid="slo-indicator">
          <span className={styles.heroLabel}>User-visible indicator · {s.config.measured_at}</span>
          <span className={styles.heroValue}>{pctOf(s.indicator)}</span>
          <span className={styles.heroFoot}>
            {int(s.eligible - s.failures)} of {int(s.eligible)} eligible requests succeeded · objective <strong data-testid="slo-objective">{pctOf(objective)}</strong>
          </span>
          <span className={styles.heroFoot}>Without any exclusion: {pctOf(s.raw_indicator)} ({int(s.raw_failures)} of {int(s.raw_total)} failed)</span>
        </section>
        <section className={styles.heroCard}>
          <span className={styles.heroLabel}>Single-window burn ({s.single_window.window})</span>
          <span className={styles.heroValueSm} data-testid="slo-burn">{burn(s.single_window.burn)}</span>
          <span className={styles.heroFoot}>Error rate {pctOf(s.single_window.error_rate)} ÷ allowed {pctOf(1 - objective)}. Shown beside the two-window decision, never instead of it.</span>
        </section>
        <section className={styles.heroCard}>
          <span className={styles.heroLabel}>Error budget ({s.budget.window_days} days)</span>
          <span className={styles.heroValueSm} data-testid="slo-budget">{pctOf(s.budget.remaining)} left</span>
          <span className={styles.heroFoot}>This window consumed {pctOf(s.budget.consumed_by_window)} of {int(s.budget.allowed_failures)} allowed failures.</span>
        </section>
        <section className={styles.heroCard}>
          <span className={styles.heroLabel}>Retry amplification</span>
          <span className={styles.heroValueSm}>{s.amplification.factor === null ? "—" : `${s.amplification.factor.toFixed(3)}×`}</span>
          <span className={styles.heroFoot}>
            {int(s.amplification.attempts)} attempts for {int(s.amplification.user_requests)} user requests. Internal error rate {pctOf(s.amplification.internal_error_rate)} vs user-visible {pctOf(s.single_window.error_rate)}.
          </span>
        </section>
      </div>

      <div className={`${styles.decision} ${s.decision.page ? styles.decisionPage : ""}`} role="status" data-testid="slo-decision">
        <Icon name={s.decision.page ? "alert" : "check"} size={16} />
        <span>
          <strong>{s.decision.page ? `Page (tier ${s.decision.tier})` : "No page"}</strong> · {s.decision.reason}
        </span>
      </div>

      <div className={ui.main2}>
        <Card title="Exclusions" subtitle="Each rule's removed requests counted separately, and the indicator recomputed without that rule, so a reviewer can disagree with it." flush testId="exclusions">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Rule</th>
                  <th scope="col">State</th>
                  <th scope="col" className="r">Removed</th>
                  <th scope="col" className="r">Of which failed</th>
                  <th scope="col" className="r">Indicator without it</th>
                </tr>
              </thead>
              <tbody>
                {s.exclusions.map((e) => (
                  <tr key={e.id} data-rule={e.id}>
                    <th scope="row">
                      <div className="mono small">{e.id}</div>
                      <div className="xs muted">{e.description}</div>
                      {e.removed_by_route.length ? <div className="xs">Source: {e.removed_by_route.map((r) => `${r.route} (${int(r.n)})`).join(", ")}</div> : null}
                    </th>
                    <td>{e.enabled ? <span className="tag tag-green">Applied</span> : <span className="tag tag-unknown">Disabled</span>}</td>
                    <td className="r num" data-testid={`removed-${e.id}`}>{int(e.removed)}</td>
                    <td className="r num">{int(e.removed_errors)}</td>
                    <td className="r num">{pctOf(e.indicator_without)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        <SloConfigForm s={s} />
      </div>

      <Card title="Burn-rate ladder" subtitle="A tier fires only when its long and short windows both reach the factor (comparator ≥). Windows the 5-minute fixture cannot cover are shown as such, never filled with zeros." flush testId="ladder">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Tier</th>
                <th scope="col" className="r">Factor</th>
                <th scope="col" className="r">Long window burn</th>
                <th scope="col" className="r">Short window burn</th>
                <th scope="col">Decision</th>
                <th scope="col">Action</th>
              </tr>
            </thead>
            <tbody>
              {s.ladder.map((t) => {
                const st = STATUS[t.status];
                return (
                  <tr key={t.tier} data-tier={t.tier} data-status={t.status}>
                    <th scope="row">Tier {t.tier}</th>
                    <td className="r num">{t.factor}×</td>
                    <td className="r num">
                      {t.long}: <strong>{t.long_burn === null ? "unknown" : burn(t.long_burn)}</strong>
                      <span className={styles.basis}>{BASIS[t.long_basis]}</span>
                    </td>
                    <td className="r num">
                      {t.short}: <strong>{t.short_burn === null ? "unknown" : burn(t.short_burn)}</strong>
                      <span className={styles.basis}>{BASIS[t.short_basis]}</span>
                    </td>
                    <td>
                      <span className={styles.ladderStatus}>
                        <Icon name={st.icon} size={13} style={{ color: st.color }} />
                        {st.label}
                      </span>
                    </td>
                    <td className="small">{t.action}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      <div className={ui.main2}>
        <ChartCard
          title="Eligible error rate per 30 seconds"
          subtitle={`${timeDhaka(s.scenario.window.start, false)}–${timeDhaka(s.scenario.window.end, false)} ${TZ_LABEL} · exclusions applied · from stored observations`}
          testId="slo-timeline"
          table={{
            caption: "Eligible error rate per 30 seconds",
            columns: ["Start", "Eligible", "Failed", "Excluded", "Error rate"],
            numeric: [false, true, true, true, true],
            rows: s.timeline.map((p) => [timeDhaka(p.t), int(p.requests), int(p.errors), int(p.excluded), pctOf(p.error_rate)]),
          }}
        >
          <TimeSeriesChart
            points={s.timeline.map((p) => ({ t: p.t, covered: true, values: { err: p.error_rate } }))}
            series={[{ key: "err", label: "Eligible error rate", color: "var(--series-1)", area: true }]}
            format={(v) => pctOf(v)}
            threshold={{ value: 1 - objective, label: `SLO ${pctOf(1 - objective)}` }}
            bucketMs={30_000}
            ariaLabel="Eligible error rate per 30 seconds"
            height={220}
          />
        </ChartCard>
        <Card title="By route" subtitle="Eligible requests after exclusions" flush>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th scope="col">Route</th><th scope="col" className="r">Eligible</th><th scope="col" className="r">Error rate</th><th scope="col" className="r">Excluded</th></tr>
              </thead>
              <tbody>
                {s.routes.map((r) => (
                  <tr key={r.route}>
                    <th scope="row" className="mono small">{r.route}</th>
                    <td className="r num">{int(r.requests)}</td>
                    <td className="r num">{pctOf(r.requests ? r.errors / r.requests : null)}</td>
                    <td className="r num">{int(r.excluded)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      </div>
    </>
  );
}

function SloConfigForm({ s }: { s: SloView }) {
  const router = useRouter();
  const [objective, setObjective] = useState(String(s.config.objective));
  const [windowDays, setWindowDays] = useState(String(s.config.window_days));
  const [rules, setRules] = useState<Record<string, boolean>>(() => Object.fromEntries(s.config.exclusions.map((e) => [e.id, e.enabled])));
  const [rationale, setRationale] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [pending, start] = useTransition();
  const disabled = !s.can_edit;

  const submit = () =>
    start(async () => {
      setMsg(null);
      const body: Record<string, unknown> = { service: s.service, rationale: rationale.trim() };
      if (Number(objective) !== s.config.objective) body.objective = Number(objective);
      if (Number(windowDays) !== s.config.window_days) body.window_days = Number(windowDays);
      const changed = Object.fromEntries(Object.entries(rules).filter(([id, on]) => s.config.exclusions.find((e) => e.id === id)?.enabled !== on));
      if (Object.keys(changed).length) body.exclusions = changed;
      const r = await sendJson<{ change: { changes: string[] } }>("PUT", "/slo", body);
      if (r.ok) {
        setMsg({ ok: true, text: `Recorded: ${r.data.change.changes.join("; ")}. Recomputed from stored data.` });
        setRationale("");
        router.refresh();
      } else setMsg({ ok: false, text: r.message });
    });

  return (
    <Card title="Configuration" subtitle="config/slo.json · values live in configuration, not code" testId="slo-config">
      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <fieldset disabled={disabled || pending} style={{ border: 0, padding: 0, margin: 0, display: "grid", gap: 12 }}>
          <div className={styles.formRow}>
            <label htmlFor="slo-objective" className="small">Objective</label>
            <select id="slo-objective" className="select" value={objective} onChange={(e) => setObjective(e.target.value)} data-testid="slo-objective-select">
              {["0.9999", "0.9995", "0.999", "0.995", "0.99", "0.98"].map((o) => (
                <option key={o} value={o}>{pctOf(Number(o))}</option>
              ))}
            </select>
          </div>
          <div className={styles.formRow}>
            <label htmlFor="slo-window" className="small">Budget window</label>
            <select id="slo-window" className="select" value={windowDays} onChange={(e) => setWindowDays(e.target.value)}>
              {["7", "14", "28", "30"].map((o) => (
                <option key={o} value={o}>{o} days</option>
              ))}
            </select>
          </div>
          <div>
            <span className="small muted">Exclusion rules</span>
            {s.config.exclusions.map((e) => (
              <label key={e.id} className={styles.toggle}>
                <input type="checkbox" checked={rules[e.id] ?? false} onChange={(ev) => setRules({ ...rules, [e.id]: ev.target.checked })} />
                <span className="mono">{e.id}</span>
              </label>
            ))}
          </div>
          <div className="field">
            <label htmlFor="slo-rationale">Rationale (recorded with your name)</label>
            <textarea id="slo-rationale" className="textarea" value={rationale} onChange={(e) => setRationale(e.target.value)} />
          </div>
          <div className="row">
            <button type="submit" className="btn btn-primary" disabled={rationale.trim().length < 3} data-testid="slo-save">
              {pending ? "Saving…" : "Apply and recompute"}
            </button>
          </div>
        </fieldset>
        {disabled ? (
          <p className="xs muted"><Icon name="shield" size={12} /> {s.edit_reason}</p>
        ) : null}
        {msg ? <div className={`callout small ${msg.ok ? "callout-green" : "callout-red"}`} role={msg.ok ? "status" : "alert"} data-testid="slo-result">{msg.text}</div> : null}
        {s.history.length ? (
          <div>
            <span className="eyebrow">Recent changes</span>
            <ul className="xs" style={{ margin: "6px 0 0", paddingLeft: 16 }}>
              {s.history.map((h) => (
                <li key={h.at}>
                  <Time iso={h.at} tz /> · {h.actor.name}: {h.changes.join("; ")}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </form>
    </Card>
  );
}
