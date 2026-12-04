import { Card } from "@/components/ui/Page";
import type { ContractSlo } from "@/lib/api/types";

const HISTORY: Record<string, string> = {
  observed: "observed: the rate of the telemetry that exists stands for the whole window",
  clean_prior: "clean prior: the part of a window with no telemetry is taken as error-free",
  covered_v1: "requires full coverage and minimum eligible traffic in each window",
};

/** GET /slo: the policy as configured on the backend, read on every request. */
export function SloPolicy({ p }: { p: ContractSlo }) {
  return (
    <Card
      title="Policy"
      subtitle={
        <>
          {p.service} · measured at {p.measured_at} · objective <strong data-testid="policy-objective">{p.objective_text}</strong> over {p.window_days} days · comparator{" "}
          <span className="mono" data-testid="policy-comparison">{p.tier_comparison}</span>
          {p.page_threshold !== null ? <> · pages from {p.page_threshold}×</> : null}
        </>
      }
      flush
      testId="slo-policy"
    >
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Tier</th>
              <th scope="col">Long / short window</th>
              <th scope="col" className="r">Factor</th>
              <th scope="col">Action</th>
            </tr>
          </thead>
          <tbody>
            {p.ladder.map((t) => (
              <tr key={t.tier} data-tier={t.tier}>
                <th scope="row">Tier {t.tier}</th>
                <td className="mono small">
                  {t.long} / {t.short}
                </td>
                <td className="r num">{t.factor === null ? "—" : `${t.factor}×`}</td>
                <td>
                  <span className={`tag ${t.action === "page" ? "tag-red" : "tag-amber"}`}>{t.action}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div style={{ padding: "10px 16px" }} className="small">
        <div>
          Exclusions:{" "}
          {p.exclusions.map((e, i) => (
            <span key={e.id}>
              {i ? ", " : ""}
              <span className="mono">{e.id}</span> <span className="muted">({e.condition}{e.enabled ? "" : ", disabled"})</span>
            </span>
          ))}
        </div>
        <div className="muted">Long windows: {HISTORY[p.long_window_history] ?? p.long_window_history}</div>
      </div>
    </Card>
  );
}
