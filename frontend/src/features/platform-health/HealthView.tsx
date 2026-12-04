import { Icon } from "@/components/ui/Icon";
import { SourceBadge } from "@/components/ui/StatusTags";
import { Time } from "@/components/ui/Time";
import { int, pct } from "@/lib/format";
import type { HealthComponent, PlatformHealth } from "@/lib/api/types";
import styles from "./health.module.css";

function StatusTag({ s }: { s: HealthComponent["status"] }) {
  if (s === "ready") return <span className="tag tag-green"><Icon name="check" size={11} />Ready</span>;
  if (s === "degraded") return <span className="tag tag-amber"><Icon name="alert" size={11} />Degraded</span>;
  if (s === "down") return <span className="tag tag-red"><Icon name="x" size={11} />Down</span>;
  return <span className="tag tag-unknown"><Icon name="question" size={11} />Unknown</span>;
}

export function HealthView({ h }: { h: PlatformHealth }) {
  const unknown = h.components.filter((c) => c.status === "unknown").length;
  return (
    <div className="stack" data-testid="platform-health">
      <p className="small">
        <SourceBadge profile={h.source_profile} /> · adapter mode <strong>{h.adapter_mode}</strong> · observed <Time iso={h.observed_at} tz /> · last event #{h.last_event_seq}
      </p>
      {unknown ? (
        <div className="callout callout-amber small" role="status">
          <strong>{unknown} component(s) have no backend evidence in this profile.</strong> They show as unknown, not healthy. Live checks (R7, R9, R13, R17) need the Compose stack.
        </div>
      ) : null}

      <div className={styles.summary}>
        <div className="panel panel-body">
          <span className="eyebrow">Commander platform SLO</span>
          <strong className="num">{pct(h.platform_slo.good, h.platform_slo.total)}</strong>
          <span className="small muted num">{int(h.platform_slo.good)} of {int(h.platform_slo.total)} good · objective {(h.platform_slo.objective * 100).toFixed(1)}% · {h.platform_slo.window}</span>
        </div>
        <div className="panel panel-body">
          <span className="eyebrow">Worker</span>
          <strong>{h.worker.state}</strong>
          <span className="small muted num">backlog {h.worker.backlog} · queue age {h.worker.queue_age_s === null ? "unknown" : `${h.worker.queue_age_s} s`} · heartbeat <Time iso={h.worker.last_heartbeat_at} /></span>
        </div>
        <div className="panel panel-body">
          <span className="eyebrow">Telemetry freshness</span>
          <strong>{h.last_sync_at ? <Time iso={h.last_sync_at} /> : <span className="unknown">unknown</span>}</strong>
          <span className="small muted">last successful observation</span>
        </div>
      </div>

      <section className="panel" aria-labelledby="comp-h">
        <div className="panel-head"><h2 id="comp-h">Components and dependencies</h2></div>
        <div className="table-wrap">
          <table className="table" data-testid="health-components">
            <thead>
              <tr><th scope="col">Component</th><th scope="col">Status</th><th scope="col">Detail</th><th scope="col">Last OK</th><th scope="col">Evidence</th></tr>
            </thead>
            <tbody>
              {h.components.map((c) => (
                <tr key={c.key} data-component={c.key} data-status={c.status}>
                  <th scope="row">{c.name}<div className="xs muted">{c.kind}</div></th>
                  <td><StatusTag s={c.status} /></td>
                  <td className="small">{c.detail}</td>
                  <td>{c.last_ok_at ? <Time iso={c.last_ok_at} /> : <span className="unknown">never</span>}</td>
                  <td className="xs">{c.evidence}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel" aria-labelledby="alerts-h">
        <div className="panel-head"><h2 id="alerts-h">Required alerts</h2><span className="small muted">Firing and clearing transitions with the underlying value</span></div>
        <div className="panel-body stack">
          {h.alerts.map((a) => (
            <article key={a.name} className={styles.alert} data-testid="platform-alert">
              <header className="row">
                <strong>{a.name}</strong>
                {a.state === "firing" ? <span className="tag tag-red">Firing</span> : a.state === "pending" ? <span className="tag tag-amber">Pending</span> : <span className="tag tag-green">Clear</span>}
              </header>
              <p className="small">Fires when: {a.condition}. Clears when: {a.clear_condition}.</p>
              <table className="table">
                <thead><tr><th scope="col">At</th><th scope="col">Transition</th><th scope="col">Value</th></tr></thead>
                <tbody>
                  {a.transitions.map((t, i) => (
                    <tr key={i}>
                      <td><Time iso={t.at} withDate /></td>
                      <td>{t.state === "firing" ? <span className="tag tag-red">fired</span> : <span className="tag tag-green">cleared</span>}</td>
                      <td className="num small">{t.value}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="xs muted">{a.evidence}</p>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}
