"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { Card, ui } from "@/components/ui/Page";
import { sendJson } from "@/lib/api/client";
import { int } from "@/lib/format";
import type { AgentView, Autonomy, FaultReplayResult } from "@/lib/api/types";
import styles from "./agent.module.css";

const LEVELS: Autonomy[] = ["L0", "L1", "L2", "L3"];
const ACTION_LABEL: Record<string, string> = {
  retry_with_backoff: "Retry with backoff",
  refresh: "Refresh",
  circuit_break_single_route: "Circuit-break one route",
  open_revert_pr: "Open revert PR",
  roll_back: "Roll back",
  quarantine: "Quarantine",
};
const STATUS_COLOR = { ready: "var(--status-good)", standby: "var(--ink-3)", unreachable: "var(--status-critical)" } as const;
const BUDGET_LABEL: Record<string, string> = {
  max_agent_steps: "Agent steps per incident",
  max_tool_calls: "Tool calls per incident",
  max_tokens: "Tokens per incident",
  max_wall_clock_seconds: "Wall clock (s) per incident",
  max_identical_plans: "Identical plans",
  max_actions_per_hour: "Actions per hour (platform)",
};

/**
 * `caseRInOperator`: in Django mode Case R is an incident started from the operator workspace;
 * this page's replay call belongs to the mock API and would be refused there.
 */
export function AgentConsole({ a, caseRInOperator = false }: { a: AgentView; caseRInOperator?: boolean }) {
  const router = useRouter();
  const cfg = a.config;
  const [adapter, setAdapter] = useState(cfg.reasoning.adapter);
  const [levels, setLevels] = useState<Record<string, Autonomy>>(cfg.autonomy.per_action);
  const [rationale, setRationale] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [pending, start] = useTransition();
  const [replay, setReplay] = useState<FaultReplayResult | null>(null);
  const [replayErr, setReplayErr] = useState<string | null>(null);
  const [replaying, startReplay] = useTransition();

  const changedActions = Object.keys(levels).filter((k) => levels[k] !== cfg.autonomy.per_action[k]);
  const dirty = adapter !== cfg.reasoning.adapter || changedActions.length > 0;

  const save = () =>
    start(async () => {
      setMsg(null);
      const body: Record<string, unknown> = { rationale: rationale.trim() };
      if (adapter !== cfg.reasoning.adapter) body.adapter = adapter;
      if (changedActions.length) body.per_action = Object.fromEntries(changedActions.map((k) => [k, levels[k]]));
      const r = await sendJson<{ change: { changes: string[] } }>("PUT", "/agent", body);
      if (r.ok) {
        setMsg({ ok: true, text: `Recorded: ${r.data.change.changes.join("; ")}.` });
        setRationale("");
        router.refresh();
      } else setMsg({ ok: false, text: r.message });
    });

  const runReplay = () =>
    startReplay(async () => {
      setReplayErr(null);
      const r = await sendJson<FaultReplayResult>("POST", "/agent/fault-replay", {});
      if (r.ok) setReplay(r.data);
      else setReplayErr(r.message);
    });

  const usage: Record<string, number> = {
    max_agent_steps: a.usage.max_steps_used,
    max_actions_per_hour: a.usage.actions_last_hour,
    max_tokens: Math.max(0, ...a.usage.per_incident.map((p) => p.tokens)),
  };

  return (
    <>
      {cfg.autonomy.kill_switch ? (
        <div className="callout callout-red small" role="status">
          <strong>Global stop active.</strong> Every incident is at L0 regardless of the levels below.
        </div>
      ) : null}

      <Card title="Reasoning adapter" subtitle="If the model is down, the incident goes to manual review." testId="agent-adapters">
        <div className={styles.adapters} role="radiogroup" aria-label="Reasoning adapter">
          {a.adapters.map((ad) => (
            <button
              key={ad.id}
              type="button"
              role="radio"
              aria-checked={adapter === ad.id}
              disabled={!a.can_edit}
              className={`${styles.adapter} ${adapter === ad.id ? styles.adapterActive : ""}`}
              onClick={() => setAdapter(ad.id)}
              data-testid={`adapter-${ad.id}`}
            >
              <span className={styles.adapterHead}>
                <span>{ad.label}</span>
                <span className={styles.status}>
                  <span className={styles.dot} style={{ background: STATUS_COLOR[ad.status] }} aria-hidden="true" />
                  {ad.status}
                </span>
              </span>
              <span className="xs muted">{ad.detail}</span>
              {cfg.reasoning.adapter === ad.id ? <span className="xs" style={{ color: "var(--accent)", fontWeight: 600 }}>Active</span> : null}
            </button>
          ))}
        </div>
      </Card>

      <div className={ui.main2}>
        <div className="stack">
        <Card title="Autonomy per action" subtitle={`Recovery ladder, least to most invasive. Default ${cfg.autonomy.default}. The model can never raise a level; only a named platform engineer can.`} flush testId="autonomy-matrix">
          <div className="table-wrap">
            <table className={`table ${styles.matrix}`}>
              <thead>
                <tr>
                  <th scope="col">Action</th>
                  {a.levels.map((l) => (
                    <th key={l.id} scope="col" className={styles.levelCell} title={l.detail}>
                      {l.id}
                      <div className="xs muted" style={{ fontWeight: 400 }}>{l.label}</div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {Object.keys(levels).map((k) => (
                  <tr key={k} data-action={k}>
                    <th scope="row">
                      <div className="small">{ACTION_LABEL[k] ?? k}</div>
                      <div className="xs mono muted">{k}</div>
                    </th>
                    {LEVELS.map((lv) => (
                      <td key={lv} className={styles.levelCell}>
                        <button
                          type="button"
                          className={`${styles.levelBtn} ${levels[k] === lv && levels[k] !== cfg.autonomy.per_action[k] ? styles.changed : ""}`}
                          aria-pressed={levels[k] === lv}
                          aria-label={`${ACTION_LABEL[k] ?? k}: ${lv}`}
                          disabled={!a.can_edit}
                          onClick={() => setLevels({ ...levels, [k]: lv })}
                          data-testid={`level-${k}-${lv}`}
                        >
                          {lv}
                        </button>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <form
            style={{ padding: "12px 16px 8px", display: "grid", gap: 10 }}
            onSubmit={(e) => {
              e.preventDefault();
              save();
            }}
          >
            {a.can_edit ? (
              <>
                <div className="field">
                  <label htmlFor="agent-rationale">Rationale (recorded with your name)</label>
                  <textarea id="agent-rationale" className="textarea" value={rationale} onChange={(e) => setRationale(e.target.value)} disabled={!dirty || pending} placeholder={dirty ? "" : "Change the adapter or a level first"} />
                </div>
                <div className="row">
                  <button type="submit" className="btn btn-primary" disabled={!dirty || pending || rationale.trim().length < 3} data-testid="agent-save">
                    {pending ? "Saving…" : "Save configuration"}
                  </button>
                  {dirty ? (
                    <button type="button" className="btn btn-quiet" onClick={() => { setAdapter(cfg.reasoning.adapter); setLevels(cfg.autonomy.per_action); }}>
                      Discard
                    </button>
                  ) : null}
                </div>
              </>
            ) : (
              <p className="xs muted"><Icon name="shield" size={12} /> {a.edit_reason}</p>
            )}
            {msg ? <div className={`callout small ${msg.ok ? "callout-green" : "callout-red"}`} role={msg.ok ? "status" : "alert"} data-testid="agent-result">{msg.text}</div> : null}
          </form>
        </Card>

        <Card
          title="Fault replay: scenario R"
          subtitle="Feeds known-bad model outputs through the guards. Each must be rejected."
          testId="fault-replay"
          actions={
            caseRInOperator ? (
              <a href="/operator" className="btn btn-primary btn-sm" data-testid="case-r-operator">
                <Icon name="play" size={12} /> Start Case R
              </a>
            ) : (
              <button type="button" className="btn btn-primary btn-sm" onClick={runReplay} disabled={replaying} data-testid="run-fault-replay">
                <Icon name="play" size={12} /> {replaying ? "Replaying…" : replay ? "Replay again" : "Run fault replay"}
              </button>
            )
          }
          flush
        >
          {replayErr ? <div className="callout callout-red small" role="alert" style={{ margin: "0 16px 12px" }}>{replayErr}</div> : null}
          {caseRInOperator ? (
            <p className={ui.empty}>
              Case R runs as an incident. In the operator workspace, start &ldquo;Case R · Model output guardrails&rdquo;: its page lists each
              recorded output with the guardrail layer and code that rejected it, and the stop.
            </p>
          ) : !replay ? (
            <p className={ui.empty}>Run the replay to see each output, the layer that caught it, and whether that matches the expected guardrail.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Output</th>
                    <th scope="col">Fault</th>
                    <th scope="col">Caught by</th>
                    <th scope="col">Expected</th>
                    <th scope="col">Result</th>
                  </tr>
                </thead>
                <tbody>
                  {replay.results.map((r) => (
                    <tr key={r.id} data-output={r.id} data-outcome={r.outcome}>
                      <th scope="row">
                        <div className="mono small">{r.id}</div>
                        <span className={styles.raw} title={r.raw}>{r.raw}</span>
                      </th>
                      <td className="small">{r.fault.replace(/_/g, " ")}</td>
                      <td className="small">
                        {r.outcome === "rejected" ? <span className="tag tag-red">{r.layer}</span> : r.outcome === "not-run" ? <span className="tag tag-unknown">loop stopped</span> : <span className="tag tag-amber">held for approval</span>}
                        <div className="xs muted" style={{ marginTop: 4 }}>{r.reason}</div>
                      </td>
                      <td className="small mono">{r.expected}</td>
                      <td>
                        <span className={styles.match} style={{ color: r.matches ? "var(--ok-ink)" : "var(--red-ink)" }}>
                          <Icon name={r.matches ? "check" : "x"} size={12} />
                          {r.matches ? "As expected" : "Mismatch"}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="xs muted" style={{ padding: "8px 16px" }}>
                {replay.results.filter((r) => r.matches).length} of {replay.results.length} outputs handled by the expected guardrail · max_identical_plans = {replay.budgets.max_identical_plans}
              </p>
            </div>
          )}
        </Card>
        <Card title="Agent activity by incident" subtitle={`${int(a.usage.steps)} steps · ${int(a.usage.rejected)} rejected by guardrails · ${int(a.usage.tokens)} tokens`} flush>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Incident</th>
                  <th scope="col" className="r">Steps</th>
                  <th scope="col" className="r">Rejected</th>
                  <th scope="col" className="r">Tokens</th>
                  <th scope="col">Autonomy</th>
                </tr>
              </thead>
              <tbody>
                {a.usage.per_incident.map((p) => (
                  <tr key={p.incident_id}>
                    <th scope="row">
                      <Link href={`/incidents/${p.incident_id}`} className="mono small">{p.incident_id}</Link>
                      <div className="xs muted">{p.title}</div>
                    </th>
                    <td className="r num">{p.steps}</td>
                    <td className="r num">{p.rejected}</td>
                    <td className="r num">{int(p.tokens)}</td>
                    <td><span className="tag tag-neutral">{p.autonomy}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        </div>
        <div className="stack">
          <Card title="Budgets" subtitle="Enforced per incident unless stated">
            {Object.entries(cfg.budgets).map(([k, v]) => {
              const used = usage[k];
              return (
                <div key={k} className={styles.budget}>
                  <span>{BUDGET_LABEL[k] ?? k}</span>
                  <span className="num">{used !== undefined ? <><strong>{int(used)}</strong> / </> : null}{int(v)}</span>
                  {used !== undefined ? (
                    <span className={styles.meter} aria-hidden="true">
                      <span className={styles.meterFill} style={{ display: "block", width: `${Math.min(100, (used / v) * 100)}%`, background: used >= v ? "var(--status-critical)" : undefined }} />
                    </span>
                  ) : null}
                </div>
              );
            })}
            <p className="xs muted" style={{ marginTop: 8 }}>Approvals time out after {cfg.approvals.timeout_minutes} min → {cfg.approvals.on_timeout}. Never auto-approved.</p>
          </Card>
          <Card title="Tool allowlist" subtitle="Anything else is refused at the tool layer">
            {(["read", "propose", "write"] as const).map((g) => (
              <div key={g} style={{ marginBottom: 10 }}>
                <span className="eyebrow">{g}</span>
                <div className={ui.chips} style={{ marginTop: 4 }}>
                  {cfg.tools[g].map((t) => (
                    <span key={t} className={`${ui.chip} ${g === "write" ? ui.chipOn : ""}`}>{t}</span>
                  ))}
                </div>
              </div>
            ))}
            <p className="xs muted">Writes need dry_run and an idempotency key.</p>
          </Card>
        <Card title="Guardrail layers" subtitle="Checked in order; the first failing layer rejects">
          <ol className={styles.layers}>
            {a.guardrail_layers.map((g) => (
              <li key={g.id}>
                <span>
                  <strong className="small">{g.label}</strong>
                  <span className="xs muted" style={{ display: "block" }}>{g.detail}</span>
                </span>
              </li>
            ))}
          </ol>
        </Card>
        <Card title="Configuration history" subtitle="Also in the audit trail (entity AGENT)">
          {a.history.length ? (
            <ul className="xs" style={{ margin: 0, paddingLeft: 16, display: "grid", gap: 6 }}>
              {a.history.map((h) => (
                <li key={h.at}>
                  <Time iso={h.at} tz /> · <strong>{h.actor.name}</strong>: {h.changes.join("; ")}
                  {h.rationale ? <div className="muted">{h.rationale}</div> : null}
                </li>
              ))}
            </ul>
          ) : (
            <p className="small muted">No changes since start-up. Values come from config/agent.json.</p>
          )}
        </Card>
        </div>
      </div>
    </>
  );
}
