import type { ReactNode } from "react";
import type { ReadResult } from "@/lib/api/types";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";

type Failure = Extract<ReadResult<unknown>, { ok: false }>;

const COPY: Record<Failure["kind"], { title: string; tone: string }> = {
  denied: { title: "You do not have access to this", tone: "callout-amber" },
  missing: { title: "Record not found", tone: "callout-unknown" },
  unavailable: { title: "Data unavailable", tone: "callout-red" },
  invalid: { title: "Projection does not match the console contract", tone: "callout-red" },
  "not-served": { title: "Not available yet", tone: "callout-unknown" },
};

/** Explicit failed / denied / missing state for a read. Never shows stale data as current. */
export function ReadFailure({ result, what, children }: { result: Failure; what: string; children?: ReactNode }) {
  const c = COPY[result.kind];
  return (
    <div className={`callout ${c.tone}`} role={result.kind === "unavailable" ? "alert" : "status"} data-testid={`read-${result.kind}`}>
      <div className="row" style={{ marginBottom: 4 }}>
        <Icon name={result.kind === "denied" ? "shield" : result.kind === "missing" || result.kind === "not-served" ? "question" : "alert"} />
        <strong>
          {c.title}: {what}
        </strong>
      </div>
      <p className="small">
        {result.message}
        {result.status ? ` (HTTP ${result.status})` : ""} · checked <Time iso={result.fetchedAt} tz />
      </p>
      {children}
    </div>
  );
}

export function EmptyState({ title, children, testId }: { title: string; children?: ReactNode; testId?: string }) {
  return (
    <div className="callout callout-unknown" role="status" data-testid={testId}>
      <strong>{title}</strong>
      {children ? <div className="small" style={{ marginTop: 4 }}>{children}</div> : null}
    </div>
  );
}
