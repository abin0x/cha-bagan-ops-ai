import Link from "next/link";
import { Card } from "@/components/ui/Page";
import { int } from "@/lib/format";
import type { BackendServiceSlo } from "@/lib/api/types";

const BASIS = {
  edge_requests: { label: "Measured", tag: "tag-green" },
  no_edge_observations: { label: "No edge data", tag: "tag-unknown" },
  internal_metrics_only: { label: "Internal only", tag: "tag-neutral" },
} as const;

const ROUTE = {
  page: { label: "Page", tag: "tag-red" },
  ticket: { label: "Ticket", tag: "tag-amber" },
  none: { label: "Quiet", tag: "tag-green" },
} as const;

/**
 * Every service in the dataset directory, as GET /api/datasets/{set}/{name}/services
 * returns it. A service on the edge path with no request observations is shown as
 * such; nothing is estimated for it.
 */
export function ServiceSlos({ datasetId, services }: { datasetId: string; services: BackendServiceSlo[] }) {
  const edge = services.filter((s) => s.edge_path);
  const measured = services.filter((s) => s.basis === "edge_requests").length;
  const letter = /scenario-([A-Z])$/.exec(datasetId)?.[1];
  const obsHref = (id: string) => `/observations?${letter ? `scenario=${letter}&` : ""}tab=metrics&id=${encodeURIComponent(id)}`;
  return (
    <Card
      title="SLO per service"
      subtitle={`${services.length} services in the ${datasetId} directory · ${edge.length} on the edge path · ${measured} with request observations`}
      flush
      testId="service-slos"
    >
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Service</th>
              <th scope="col">Basis</th>
              <th scope="col" className="r">Requests</th>
              <th scope="col" className="r">Error rate</th>
              <th scope="col" className="r">Burn</th>
              <th scope="col">Alert</th>
              <th scope="col">Internal metrics</th>
            </tr>
          </thead>
          <tbody>
            {services.map((s) => {
              const b = BASIS[s.basis];
              const route = s.slo?.ladder.alert?.route;
              const hasData = s.basis === "edge_requests" && s.slo;
              return (
                <tr key={s.service} data-service={s.service} data-basis={s.basis}>
                  <th scope="row">
                    <div className="mono small">{s.service}</div>
                    <div className="xs muted">
                      {s.owner || "no owner"} · {s.edge_path ? "edge path" : "off edge path"}
                    </div>
                  </th>
                  <td>
                    <span className={`tag ${b.tag}`} title={s.basis_text}>
                      {b.label}
                    </span>
                    <div className="xs muted" style={{ maxWidth: 260 }}>{s.basis_text}</div>
                  </td>
                  <td className="r num">{hasData ? int(s.slo!.raw.requests) : "—"}</td>
                  <td className="r num">{hasData ? s.slo!.indicator.error_rate_text : "—"}</td>
                  <td className="r num">{hasData ? s.slo!.indicator.burn.text : "—"}</td>
                  <td>{hasData && route ? <span className={`tag ${ROUTE[route].tag}`}>{ROUTE[route].label}</span> : <span className="xs muted">—</span>}</td>
                  <td className="small">
                    {s.internal_metrics.length ? (
                      <ul className="plain" style={{ margin: 0, padding: 0, listStyle: "none" }}>
                        {s.internal_metrics.slice(0, 4).map((m) => (
                          <li key={m.id} className="xs">
                            <Link href={obsHref(m.id)} className="mono">
                              {m.id}
                            </Link>{" "}
                            <span className="muted">{m.name}</span> {m.value === null ? "" : <strong className="num">{int(m.value)}</strong>}
                          </li>
                        ))}
                        {s.internal_metrics.length > 4 ? <li className="xs muted">+{s.internal_metrics.length - 4} more</li> : null}
                      </ul>
                    ) : (
                      <span className="xs muted">none name it</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
