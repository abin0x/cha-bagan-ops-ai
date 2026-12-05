import { Card } from "@/components/ui/Page";
import { int } from "@/lib/format";
import type { BackendAffected, BackendErrorBudget } from "@/lib/api/types";

/**
 * The affected set (R3) as the backend computed it: one row per service and route, with
 * the user-visible counts and the traffic an exclusion removed beside them. Nothing is
 * computed here.
 */
export function AffectedSetCard({ a, testId = "affected-set" }: { a: BackendAffected; testId?: string }) {
  const services = a.affected_services;
  const title = services.length
    ? `Affected: ${services.join(", ")} · ${a.affected_routes.length} route${a.affected_routes.length === 1 ? "" : "s"}`
    : "Affected: nothing above the objective";
  return (
    <Card title={title} subtitle={`${a.rule}.`} flush testId={testId}>
      {a.routes.length ? (
        <div className="table-wrap">
          <table className="table" data-testid={`${testId}-routes`}>
            <thead>
              <tr>
                <th scope="col">Service · route</th>
                <th scope="col">State</th>
                <th scope="col" className="r">User-visible requests</th>
                <th scope="col" className="r">Failed</th>
                <th scope="col" className="r">Error rate</th>
                <th scope="col" className="r">Excluded (failed)</th>
              </tr>
            </thead>
            <tbody>
              {a.routes.map((r) => (
                <tr key={`${r.service} ${r.route}`} data-route={r.route} data-affected={r.affected ? "yes" : "no"}>
                  <th scope="row">
                    <div className="mono small">{r.route}</div>
                    <div className="xs muted mono">{r.service}</div>
                  </th>
                  <td>{r.affected ? <span className="tag tag-red">Affected</span> : <span className="tag tag-green">Within objective</span>}</td>
                  <td className="r num">{int(r.requests)}</td>
                  <td className="r num">{int(r.errors)}</td>
                  <td className="r num">{r.error_rate_text}</td>
                  <td className="r num">
                    {int(r.excluded)} <span className="muted">({int(r.excluded_errors)})</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      <p className="small muted" style={{ padding: "10px 16px" }}>
        Users: {a.users_text}.{a.notes.map((n) => ` ${n}.`).join("")}
      </p>
    </Card>
  );
}

/** One line on the error budget left (R1). */
export function budgetLine(b: BackendErrorBudget): string {
  if (b.status !== "ok") return `Error budget: ${b.remaining_text}`;
  return `${b.remaining_text} of the ${b.window} error budget left · ${b.time_left_text}`;
}
