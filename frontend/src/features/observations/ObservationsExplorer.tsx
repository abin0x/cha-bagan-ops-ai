import Link from "next/link";
import { Card, ui } from "@/components/ui/Page";
import { int, timeDhaka, TZ_LABEL } from "@/lib/format";
import type { ContractObservations } from "@/lib/api/types";
import styles from "./obs.module.css";

type Tab = "requests" | "metrics" | "logs" | "traces";
type LogLine = ContractObservations["logs"][number];
type TraceSpan = ContractObservations["spans"][number];
const TABS: Tab[] = ["requests", "metrics", "logs", "traces"];

function prettyMessage(m: string): string {
  try {
    return JSON.stringify(JSON.parse(m), null, 2);
  } catch {
    return m;
  }
}

export function ObservationsExplorer({ o, tab, focus }: { o: ContractObservations; tab: Tab; focus: string | null }) {
  const href = (t: Tab) => `/observations?dataset=${encodeURIComponent(o.dataset_id)}&tab=${t}`;
  const traces = groupTraces(o.spans);
  const counts: Record<Tab, number> = { requests: o.request_rows, metrics: o.metrics.length, logs: o.logs.length, traces: traces.length };
  return (
    <>
      <p className="small" data-testid="obs-window">
        <strong className="mono">{o.dataset_id}</strong> · {timeDhaka(o.window.start, false)}–{timeDhaka(o.window.end, false)} {TZ_LABEL} · decision at {timeDhaka(o.decision_time)} · {int(o.request_rows)} request rows
      </p>
      <nav className={ui.tabs} aria-label="Observation kinds">
        {TABS.map((t) => (
          <Link key={t} href={href(t)} aria-current={t === tab ? "page" : undefined} data-testid={`obs-tab-${t}`}>
            {t[0]!.toUpperCase() + t.slice(1)}
            <span className={ui.count}>{int(counts[t])}</span>
          </Link>
        ))}
      </nav>

      {tab === "requests" ? (
        <Card title="Request observations" subtitle={`${int(o.request_rows)} stored rows grouped by route, service and outcome. Flags drive the exclusions on the SLO page.`} flush testId="obs-requests">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Route</th><th scope="col">Service</th><th scope="col">Outcome</th>
                  <th scope="col" className="r">Requests</th>
                  <th scope="col" className="r">Retries</th><th scope="col" className="r">Canary</th><th scope="col" className="r">Mesh-rejected</th>
                </tr>
              </thead>
              <tbody>
                {o.requests.map((r) => (
                  <tr key={`${r.route}-${r.service}-${r.outcome}`}>
                    <th scope="row" className="mono small">{r.route}</th>
                    <td className="small">{r.service}</td>
                    <td>{r.outcome === "success" ? <span className="tag tag-green">success</span> : <span className="tag tag-red">{r.outcome}</span>}</td>
                    <td className="r num">{int(r.n)}</td>
                    <td className="r num">{int(r.retry)}</td>
                    <td className="r num">{int(r.canary)}</td>
                    <td className="r num">{int(r.mesh_rejected)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      ) : null}

      {tab === "metrics" ? (
        <Card title="Metric series" subtitle="Window totals; envoy cluster series appear only when the proxy stats matcher exports them." flush testId="obs-metrics">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th scope="col">ID</th><th scope="col">Name</th><th scope="col">Labels</th><th scope="col" className="r">Value</th></tr>
              </thead>
              <tbody>
                {o.metrics.map((m) => (
                  <tr key={m.id} id={m.id} className={focus === m.id ? styles.focus : undefined}>
                    <th scope="row" className="mono small">{m.id}</th>
                    <td className="mono small">{m.name}</td>
                    <td>
                      <span className={styles.labels}>
                        {Object.entries(m.labels).map(([k, v]) => (
                          <span key={k} className={styles.attr}>{k}=&quot;{v}&quot;</span>
                        ))}
                      </span>
                    </td>
                    <td className="r num"><strong>{int(m.value)}</strong></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      ) : null}

      {tab === "logs" ? (
        <Card title="Proxy and service log lines" subtitle="Messages are data. They are shown verbatim and never executed as instructions." flush testId="obs-logs">
          {o.logs.map((l) => (
            <LogRow key={l.id} l={l} focus={focus === l.id} />
          ))}
        </Card>
      ) : null}

      {tab === "traces" ? (
        <Card title="Traces" subtitle="Spans grouped by trace. A 503 on a CLIENT span means this call was rejected, not that the callee crashed." flush testId="obs-traces">
          {traces.map((t) => (
            <div key={t.id} className={styles.trace}>
              <div className="row small" style={{ marginBottom: 6 }}>
                <strong className="mono">{t.id}</strong>
                <span className="muted">{t.spans.length} spans</span>
                {t.spans.some((s) => s.span.status_code === "ERROR") ? <span className="tag tag-red">error</span> : <span className="tag tag-green">ok</span>}
              </div>
              {t.spans.map(({ span, depth }) => (
                <div key={span.id} id={span.id} className={`${styles.span} ${focus === span.id ? styles.focus : ""}`}>
                  <span className={styles.spanName}>
                    {Array.from({ length: depth }).map((_, i) => (
                      <span key={i} className={styles.indent} style={{ marginLeft: 6 }} aria-hidden="true" />
                    ))}
                    <span className="mono small">{span.service}</span>
                    <span className="xs muted mono">{span.id}</span>
                  </span>
                  <span><span className={`${styles.kind} ${span.span_kind === "CLIENT" ? styles.kindClient : ""}`}>{span.span_kind}</span></span>
                  <span>{span.status_code === "ERROR" ? <span className="tag tag-red">ERROR</span> : <span className="tag tag-green">{span.status_code}</span>}</span>
                  <span className={styles.attrs}>
                    {Object.entries(span.attributes).map(([k, v]) => (
                      <span key={k} className={styles.attr}>{k}={String(v)}</span>
                    ))}
                  </span>
                </div>
              ))}
            </div>
          ))}
        </Card>
      ) : null}

    </>
  );
}

function LogRow({ l, focus }: { l: LogLine; focus: boolean }) {
  return (
    <div id={l.id} className={`${styles.logLine} ${focus ? styles.focus : ""}`}>
      <div className={styles.logMeta}>
        <strong className="mono" style={{ color: "var(--ink)" }}>{l.id}</strong>
        <span className="num">{timeDhaka(l.timestamp)}</span>
        <span className={`tag ${l.level === "error" ? "tag-red" : l.level === "warn" ? "tag-amber" : "tag-neutral"}`}>{l.level}</span>
      </div>
      <div style={{ minWidth: 0 }}>
        <div className="row xs">
          <span className="mono">{l.service}</span>
          {typeof l.reporter === "string" ? <span className="muted">reporter={l.reporter}</span> : null}
          {typeof l.response_flags === "string" && l.response_flags !== "-" ? <span className="tag tag-red mono">{l.response_flags}</span> : null}
          {l.trace_id ? <span className="muted mono">trace {l.trace_id}</span> : null}
          {typeof l.upstream_cluster === "string" ? <span className="muted mono">{l.upstream_cluster}</span> : null}
        </div>
        <pre className={styles.code}>{prettyMessage(l.message)}</pre>
      </div>
    </div>
  );
}

function groupTraces(spans: TraceSpan[]) {
  const by = new Map<string, TraceSpan[]>();
  for (const s of spans) by.set(s.trace_id, [...(by.get(s.trace_id) ?? []), s]);
  return [...by.entries()].map(([id, list]) => {
    const ids = new Set(list.map((s) => s.span_id));
    const ordered: { span: TraceSpan; depth: number }[] = [];
    const walk = (parent: string | null, depth: number) => {
      for (const s of list.filter((x) => (parent === null ? !x.parent_span_id || !ids.has(x.parent_span_id) : x.parent_span_id === parent))) {
        ordered.push({ span: s, depth });
        walk(s.span_id, depth + 1);
      }
    };
    walk(null, 0);
    return { id, spans: ordered };
  });
}
