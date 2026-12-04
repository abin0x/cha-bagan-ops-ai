import type { Metadata } from "next";
import { chooseDataset, DatasetPicker } from "@/components/DatasetPicker";
import { Icon } from "@/components/Icon";
import { ReadFailure } from "@/components/StateMessage";
import { Card, PageHeader } from "@/components/ui/Page";
import styles from "@/features/services/services.module.css";
import { getContractServices } from "@/lib/api/server";
import type { ContractServices } from "@/lib/api/types";

export const metadata: Metadata = { title: "Services" };

type Svc = ContractServices["services"][number];

function Node({ s, id, first, off }: { s: Svc | undefined; id: string; first?: boolean; off?: boolean }) {
  return (
    <div className={`${styles.node} ${first ? styles.nodeSli : ""} ${off ? styles.nodeOff : ""}`} data-service={id}>
      <strong>{id}</strong>
      <span>{s ? s.owner : "not in the directory"}</span>
    </div>
  );
}

export default async function ServicesPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const choice = await chooseDataset(await searchParams);
  const r = choice.dataset ? await getContractServices(choice.dataset) : null;
  return (
    <div className="stack" data-testid="services-page">
      <PageHeader
        title="Services"
        description="The service directory of the selected dataset: owning teams, the edge request path and the declared emergency pattern, as the backend reads them."
        endpoints={["GET /services?dataset={id}"]}
      />
      <DatasetPicker action="/services" choice={choice} />
      {!r ? (
        <p className="small muted">The backend lists no dataset.</p>
      ) : !r.ok ? (
        <ReadFailure result={r} what={`service directory for ${choice.dataset}`} />
      ) : (
        <ServicesBody d={r.data} />
      )}
    </div>
  );
}

function ServicesBody({ d }: { d: ContractServices }) {
  const by = new Map(d.services.map((s) => [s.id, s]));
  const onPath = new Set(d.edge_path.flat());
  const off = d.services.filter((s) => !onPath.has(s.id));
  const hops = d.edge_path;
  return (
    <>
      <Card title="Edge request path" subtitle={`From the edge inward, as the ${d.dataset_id} directory declares it.`} testId="edge-path">
        <div className={styles.path} aria-label={`Edge path: ${hops.map((h) => (Array.isArray(h) ? h.join(", ") : h)).join(" to ")}`}>
          {hops.map((hop, i) => (
            <span key={i} style={{ display: "contents" }}>
              {Array.isArray(hop) ? (
                <div className={styles.fan}>
                  {hop.map((id) => (
                    <Node key={id} id={id} s={by.get(id)} />
                  ))}
                </div>
              ) : (
                <Node id={hop} s={by.get(hop)} first={i === 0} />
              )}
              {i < hops.length - 1 ? <span className={styles.arrow} aria-hidden="true">→</span> : null}
            </span>
          ))}
        </div>
        {off.length ? (
          <div className={styles.offPath}>
            <span className="eyebrow">Off the edge path</span>
            {off.map((s) => (
              <Node key={s.id} id={s.id} s={s} off />
            ))}
          </div>
        ) : null}
      </Card>

      <Card
        title="Service directory"
        subtitle={
          <>
            {d.services.length} services · emergency pattern <span className="mono">{d.declared_emergency_pattern ?? "none declared"}</span>
          </>
        }
        flush
        testId="service-table"
      >
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Service</th>
                <th scope="col">Owner</th>
                <th scope="col">Edge path</th>
              </tr>
            </thead>
            <tbody>
              {d.services.map((s) => (
                <tr key={s.id} data-service={s.id}>
                  <th scope="row">
                    <div className={styles.svcId}>{s.id}</div>
                  </th>
                  <td className="mono small">{s.owner}</td>
                  <td>
                    {s.edge_path ? (
                      <span className="tag tag-green">
                        <Icon name="check" size={11} />
                        On edge path
                      </span>
                    ) : (
                      <span className="tag tag-unknown">Off path</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}
