import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { Card, ui } from "@/components/ui/Page";
import type { BackendCheck, BackendProbe } from "@/lib/api/types";

function CheckTag({ c }: { c: BackendCheck | undefined }) {
  if (!c) return <span className="tag tag-unknown">Not checked</span>;
  if (c.status === "ok") return <span className="tag tag-green"><Icon name="check" size={11} />OK</span>;
  if (c.status === "degraded") return <span className="tag tag-amber"><Icon name="alert" size={11} />Degraded</span>;
  return <span className="tag tag-red"><Icon name="x" size={11} />Down</span>;
}

/**
 * The Django backend as the console sees it: which instances answered (HAProxy
 * round-robin shows through X-Instance), readiness with its checks, and which
 * adapter serves each port. Nothing here is inferred; every value is a response.
 */
export function BackendPanel({ p }: { p: BackendProbe }) {
  const answered = p.hits.filter((h) => h.http !== null);
  const instances = [...new Set(answered.map((h) => h.instance).filter((x): x is string => !!x))];
  const reachable = answered.length > 0;
  const ready = p.ready;
  const worker = ready?.checks.worker ?? p.status?.worker;

  return (
    <Card
      title="Backend API"
      subtitle={
        <>
          Probed now at <span className="mono">{p.origin}</span> · <Time iso={p.checked_at} tz />
        </>
      }
      testId="backend-health"
    >
      {!reachable ? (
        <div className="callout callout-red small" role="alert" data-testid="backend-unreachable">
          <strong>The backend did not answer.</strong> {p.hits[0]?.error ?? "unreachable"}. Start it with <span className="mono">docker compose up -d</span>, or set <span className="mono">CHABAGAN_BACKEND_ORIGIN</span>.
        </div>
      ) : (
        <div className="stack">
          <div className={ui.grid4}>
            <div className={ui.metric}>
              <span className={ui.metricLabel}>Readiness</span>
              <span className={ui.metricValue} data-testid="backend-ready">
                {ready ? (ready.status === "ready" ? "Ready" : "Not ready") : "Unknown"}
              </span>
              <span className={ui.metricFoot}>{ready?.degraded.length ? `degraded: ${ready.degraded.join(", ")}` : "no degraded dependency"}</span>
            </div>
            <div className={ui.metric}>
              <span className={ui.metricLabel}>Instances answering</span>
              <span className={ui.metricValue} data-testid="backend-instances">{instances.length}</span>
              <span className={ui.metricFoot}>{instances.join(", ") || "no X-Instance header"}</span>
            </div>
            <div className={ui.metric}>
              <span className={ui.metricLabel}>Events stored</span>
              <span className={ui.metricValue}>{p.status ? p.status.events_stored.toLocaleString("en-US") : "—"}</span>
              <span className={ui.metricFoot}>audit store: {p.status?.ports.audit_store ?? "unknown"}</span>
            </div>
            <div className={ui.metric}>
              <span className={ui.metricLabel}>Worker</span>
              <span className={ui.metricValue}>{worker ? (worker.status === "ok" ? "Running" : worker.status === "degraded" ? "Stale" : "Down") : "Unknown"}</span>
              <span className={ui.metricFoot}>
                {worker?.worker_id ? `${worker.worker_id} · seen ${worker.last_seen_seconds_ago ?? "?"} s ago` : (worker?.detail ?? "no heartbeat")}
              </span>
            </div>
          </div>

          <div className={ui.grid2}>
            <dl className={ui.kv} aria-label="Readiness checks">
              <dt>Database</dt>
              <dd><CheckTag c={ready?.checks.database} />{ready?.checks.database.error ? <span className="xs muted"> {ready.checks.database.error}</span> : null}</dd>
              <dt>Worker</dt>
              <dd><CheckTag c={ready?.checks.worker} /></dd>
              <dt>Platform time</dt>
              <dd className="mono small">{p.status?.platform_time ?? "unknown"}</dd>
            </dl>
            <dl className={ui.kv} aria-label="Adapters per port">
              {p.status ? (
                Object.entries(p.status.ports).map(([port, adapter]) => (
                  <div key={port} style={{ display: "contents" }}>
                    <dt className="mono small">{port}</dt>
                    <dd><span className="tag tag-neutral">{adapter}</span></dd>
                  </div>
                ))
              ) : (
                <>
                  <dt>Ports</dt>
                  <dd className="muted small">GET /status did not answer</dd>
                </>
              )}
            </dl>
          </div>

          <div className="table-wrap">
            <table className="table" aria-label="Probe responses">
              <thead>
                <tr>
                  <th scope="col">Request</th>
                  <th scope="col">HTTP</th>
                  <th scope="col">Instance</th>
                  <th scope="col" className="r">Time</th>
                </tr>
              </thead>
              <tbody>
                {p.hits.map((h, i) => (
                  <tr key={i}>
                    <th scope="row" className="mono small" style={{ fontWeight: 400 }}>GET {h.path}</th>
                    <td>
                      {h.http === null ? (
                        <span className="tag tag-red">{h.error}</span>
                      ) : (
                        <span className={`tag ${h.http < 300 ? "tag-green" : h.http === 503 ? "tag-amber" : "tag-red"}`}>{h.http}</span>
                      )}
                    </td>
                    <td className="mono small">{h.instance ?? "—"}</td>
                    <td className="r num small">{h.ms} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Card>
  );
}
