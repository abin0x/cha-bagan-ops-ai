import Link from "next/link";
import { Icon } from "@/components/ui/Icon";

/**
 * Shown where this console cannot read the incident routes: Django serves them only to a
 * named, signed-in operator (cb_operator_session), and this console holds no such session.
 * Nothing is filled in from sample data; the reader is pointed at where the work happens.
 */
export function OperatorHandoff() {
  return (
    <section className="panel" data-testid="operator-handoff" aria-labelledby="handoff-h">
      <div className="panel-head">
        <h2 id="handoff-h">The incident workflow runs in the signed-in operator workspace</h2>
      </div>
      <div className="panel-body stack" style={{ gap: 14 }}>
        <p className="small muted" style={{ maxWidth: 820 }}>
          Django answers <span className="mono">/incidents</span> only for a named operator with a server-side role (<span className="mono">sre</span>,{" "}
          <span className="mono">owner:&lt;service&gt;</span>, <span className="mono">platform</span>). Every review, approval and closure is recorded with that name, an
          idempotency key and a CSRF token, so it happens there rather than in this read-only console.
        </p>
        <ol className="small" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 6 }}>
          <li>
            Create an operator: <code>docker compose exec api1 python manage.py create_operator alice --role sre</code>
          </li>
          <li>
            Sign in at <span className="mono">/operator</span> and start an investigation on a dataset, for example <span className="mono">corrected/scenario-A</span>.
          </li>
          <li>Review the cited finding (H1). With controlled recovery enabled, a platform engineer approves the exact pull request (H2) and the SRE closes after the measured hold (H3).</li>
        </ol>
        <div className="row">
          <a href="/operator" className="btn btn-primary btn-sm">
            Open the operator workspace
            <Icon name="external" size={12} />
          </a>
          <Link href="/diagnosis" className="btn btn-sm">
            Read an investigation here
          </Link>
        </div>
      </div>
    </section>
  );
}
