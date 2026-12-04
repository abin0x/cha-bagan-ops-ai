import type { Metadata } from "next";
import { Icon } from "@/components/Icon";
import { ReadFailure } from "@/components/StateMessage";
import { Card, PageHeader, ui } from "@/components/ui/Page";
import styles from "@/features/services/services.module.css";
import { getServices } from "@/lib/api/server";
import { pctOf } from "@/lib/format";
import type { ServiceEntry } from "@/lib/api/types";

export const metadata: Metadata = { title: "Services" };

function Node({ s, sli, off }: { s: ServiceEntry | undefined; sli?: boolean; off?: boolean }) {
  if (!s) return null;
  return (
    <div className={`${styles.node} ${sli ? styles.nodeSli : ""} ${off ? styles.nodeOff : ""}`} data-service={s.id}>
      <strong>{s.id}</strong>
      <span>{s.owner}{sli ? " · SLI measured here" : ""}</span>
    </div>
  );
}

export default async function ServicesPage() {
  const r = await getServices();
  return (
    <div className="stack" data-testid="services-page">
      <PageHeader
        title="Services"
        description="Service directory, owning teams, edge-path membership and the control-plane objects the platform reads. Only edge-path requests count toward the user-visible indicator."
        endpoints={["GET /services"]}
      />
      {!r.ok ? (
        <ReadFailure result={r} what="service directory" />
      ) : (
        <ServicesBody d={r.data} />
      )}
    </div>
  );
}

function ServicesBody({ d }: { d: import("@/lib/api/types").ServiceDirectory }) {
  const by = new Map(d.services.map((s) => [s.id, s]));
  const chain = d.edge_path;
  const linear = chain.filter((x): x is string => typeof x === "string");
  const fan = chain.find((x): x is string[] => Array.isArray(x)) ?? [];
  const onPath = new Set([...linear, ...fan]);
  const off = d.services.filter((s) => !onPath.has(s.id));
  return (
    <>
      <Card title="Edge request path" subtitle="gateway-edge → payments-api → dependencies. The user-visible SLI is measured at the edge." testId="edge-path">
        <div className={styles.path} aria-label={`Edge path: ${linear.join(" to ")} to ${fan.join(", ")}`}>
          {linear.map((id, i) => (
            <span key={id} style={{ display: "contents" }}>
              <Node s={by.get(id)} sli={i === 0} />
              <span className={styles.arrow} aria-hidden="true">→</span>
            </span>
          ))}
          <div className={styles.fan}>
            {fan.map((id) => (
              <Node key={id} s={by.get(id)} />
            ))}
          </div>
        </div>
        <div className={styles.offPath}>
          <span className="eyebrow">Off the edge path</span>
          {off.map((s) => (
            <Node key={s.id} s={s} off />
          ))}
        </div>
      </Card>

      <Card title="Service directory" subtitle={`${d.services.length} services · emergency pattern ${d.declared_emergency_pattern} · source ${d.source}`} flush testId="service-table">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Service</th>
                <th scope="col">Owner</th>
                <th scope="col">Edge path</th>
                <th scope="col">Objective</th>
                <th scope="col">Notes</th>
              </tr>
            </thead>
            <tbody>
              {d.services.map((s) => (
                <tr key={s.id} data-service={s.id}>
                  <th scope="row">
                    <div className={styles.svcId}>{s.id}</div>
                    <div className="xs muted">{s.name}</div>
                  </th>
                  <td className="mono small">{s.owner}</td>
                  <td>
                    {s.edge_path ? (
                      <span className="tag tag-green"><Icon name="check" size={11} />On edge path</span>
                    ) : (
                      <span className="tag tag-unknown">Off path</span>
                    )}
                  </td>
                  <td className="num small">{s.slo ? `${pctOf(s.slo.objective)} · ${s.slo.window_days}d` : <span className="muted">not configured</span>}</td>
                  <td className="small">{s.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <div className={ui.grid2}>
        <Card title="Control-plane objects" subtitle="Near-identical names are deliberate: match by ownership and path, never by name similarity." flush>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th scope="col">Object</th><th scope="col">Kind</th><th scope="col">Notes</th></tr>
              </thead>
              <tbody>
                {d.objects.map((o) => (
                  <tr key={o.object}>
                    <th scope="row" className="mono small">{o.object}</th>
                    <td className="small">{o.kind}</td>
                    <td className="small">{o.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        <Card title="Configuration repositories and controllers" flush>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th scope="col">Repository</th><th scope="col">Contents</th><th scope="col">Controller</th></tr>
              </thead>
              <tbody>
                {d.repositories.map((r) => (
                  <tr key={r.repo}>
                    <th scope="row" className="mono small">{r.repo}</th>
                    <td className="small">{r.contents}</td>
                    <td className="small">{r.controller}</td>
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
