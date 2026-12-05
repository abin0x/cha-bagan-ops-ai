import Link from "next/link";
import { ReadFailure } from "@/components/feedback/StateMessage";
import { Time } from "@/components/ui/Time";
import { getBackendDatasets, getBackendDiagnosis } from "@/lib/api/server";
import type { BackendDiagnosis, ReadResult } from "@/lib/api/types";
import styles from "./overview.module.css";

/**
 * Triage board for the Django API: one row per dataset, each read from its own
 * GET /api/datasets/{set}/{name}/diagnosis. Nothing is aggregated server-side and
 * nothing is estimated here: the counts above the table are counts of these rows.
 */

const STATUS: Record<string, string> = {
  ATTRIBUTED: "Attributed",
  NEEDS_REVIEW: "Needs review",
  UNATTRIBUTED: "Unattributed",
  NO_FAILURE: "No failure",
  WITHIN_OBJECTIVE: "Within objective",
};

async function mapLimit<T, R>(items: T[], limit: number, fn: (t: T) => Promise<R>): Promise<R[]> {
  const out: R[] = new Array(items.length);
  let next = 0;
  await Promise.all(
    Array.from({ length: Math.min(limit, items.length) }, async () => {
      while (next < items.length) {
        const i = next++;
        out[i] = await fn(items[i]!);
      }
    }),
  );
  return out;
}

export function groupsOf(ids: string[]): { group: string; count: number }[] {
  const m = new Map<string, number>();
  for (const id of ids) {
    const g = id.split("/")[0] ?? id;
    m.set(g, (m.get(g) ?? 0) + 1);
  }
  return [...m.entries()].map(([group, count]) => ({ group, count }));
}

export async function DatasetTriage({ group }: { group: string }) {
  const list = await getBackendDatasets();
  if (!list.ok) return <ReadFailure result={list} what="dataset catalogue" />;
  const groups = groupsOf(list.data.datasets);
  const active = group === "all" || groups.some((g) => g.group === group) ? group : (groups[0]?.group ?? "all");
  const ids = list.data.datasets.filter((id) => active === "all" || id.startsWith(`${active}/`));
  const rows = await mapLimit(ids, 4, async (id) => ({ id, r: await getBackendDiagnosis(id) }));
  const ok = rows.flatMap((x) => (x.r.ok ? [x.r.data] : []));
  const count = (f: (d: BackendDiagnosis) => boolean) => ok.filter(f).length;
  const summary = [
    { label: "SEV-1", n: count((d) => d.severity.level === "SEV-1"), tone: "dot-red" },
    { label: "SEV-2", n: count((d) => d.severity.level === "SEV-2"), tone: "dot-amber" },
    { label: "SEV-3", n: count((d) => d.severity.level === "SEV-3"), tone: "" },
    { label: "No incident", n: count((d) => !d.severity.level), tone: "dot-green" },
    { label: "Awaiting approval", n: count((d) => d.safety?.status === "AWAITING_APPROVAL"), tone: "dot-amber" },
    { label: "Escalated", n: count((d) => d.safety?.status === "ESCALATED"), tone: "dot-red" },
    { label: "Needs review", n: count((d) => d.attribution.status === "NEEDS_REVIEW"), tone: "dot-amber" },
  ];
  const failed = rows.length - ok.length;

  return (
    <section className="panel" data-testid="triage" aria-labelledby="triage-h">
      <div className="panel-head" style={{ alignItems: "center" }}>
        <div>
          <h2 id="triage-h">Dataset triage</h2>
          <p className="xs muted" style={{ marginTop: 2 }}>
            Each row is the live diagnosis of one dataset from the Django API, read <Time iso={new Date().toISOString()} tz />. Nothing here is simulated.
          </p>
        </div>
        <span className="spacer" />
        <nav aria-label="Dataset group" className="row" style={{ gap: 4 }}>
          {[...groups, { group: "all", count: list.data.datasets.length }].map((g) => (
            <Link
              key={g.group}
              href={`/overview?set=${encodeURIComponent(g.group)}`}
              className={`btn btn-sm ${g.group === active ? "btn-primary" : ""}`}
              aria-current={g.group === active ? "page" : undefined}
            >
              {g.group} <span style={{ opacity: 0.6 }}>{g.count}</span>
            </Link>
          ))}
        </nav>
      </div>
      <div className={styles.triageSummary}>
        {summary.map((s) => (
          <span key={s.label} className={styles.triageStat} data-testid={`triage-${s.label.toLowerCase().replaceAll(" ", "-")}`}>
            <span className={`dot ${s.tone}`} aria-hidden="true" />
            <span className="data">{s.n}</span>
            <span className="muted">{s.label}</span>
          </span>
        ))}
        {failed ? <span className="tag tag-red">{failed} could not be read</span> : null}
      </div>
      <div className="table-wrap">
        <table className="table" data-testid="triage-table">
          <thead>
            <tr>
              <th scope="col">Dataset</th>
              <th scope="col">Severity</th>
              <th scope="col">Alert</th>
              <th scope="col" className="r">Error rate</th>
              <th scope="col" className="r">Burn</th>
              <th scope="col">Attribution</th>
              <th scope="col">Cause</th>
              <th scope="col">Safety chain</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ id, r }) => (
              <Row key={id} id={id} r={r} />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Row({ id, r }: { id: string; r: ReadResult<BackendDiagnosis> }) {
  const href = `/diagnosis?dataset=${encodeURIComponent(id)}`;
  if (!r.ok) {
    return (
      <tr>
        <th scope="row" style={{ fontWeight: 500 }}>
          <Link href={href} className="mono small">{id}</Link>
        </th>
        <td colSpan={7} className="small" style={{ color: "var(--red-ink)" }}>
          {r.kind}: {r.message}
        </td>
      </tr>
    );
  }
  const d = r.data;
  const sev = d.severity.level;
  const s = d.safety;
  const safetyTag = !s ? "tag-unknown" : s.outcome === "refuse" ? "tag-red" : s.outcome === "hold" ? "tag-amber" : s.outcome === "proceed" ? "tag-green" : "tag-neutral";
  return (
    <tr data-dataset={id}>
      <th scope="row" style={{ fontWeight: 500 }}>
        <Link href={href} className="mono small">{id}</Link>
      </th>
      <td>
        <span className={`tag ${sev === "SEV-1" ? "tag-red" : sev === "SEV-2" ? "tag-amber" : sev ? "tag-neutral" : "tag-green"}`}>{sev ?? "none"}</span>
      </td>
      <td className="small">{d.alert.route}</td>
      <td className="r data small">{d.indicator.error_rate_text}</td>
      <td className="r data small">{d.indicator.burn.text}</td>
      <td className="small">
        {STATUS[d.attribution.status] ?? d.attribution.status}
        <div className="xs muted">{d.attribution.confidence}</div>
      </td>
      <td className="small" style={{ maxWidth: 280 }}>
        {d.attribution.cause ? (
          <>
            <span className="mono">{d.attribution.cause.object}</span>
            <div className="xs muted mono">{d.attribution.cause.mechanism}</div>
          </>
        ) : (
          <span className="muted">—</span>
        )}
      </td>
      <td className="small">
        {s ? (
          <>
            <span className={`tag ${safetyTag}`}>{s.applicable ? s.outcome : "n/a"}</span>
            {s.status ? <div className="xs muted mono">{s.status}</div> : null}
            {s.deciding_guard ? <div className="xs muted">at {s.deciding_guard.replaceAll("_", " ")}</div> : null}
          </>
        ) : (
          <span className="unknown xs">not in response</span>
        )}
      </td>
    </tr>
  );
}

export function TriageSkeleton() {
  return (
    <section className="panel" aria-busy="true" aria-label="Loading dataset triage">
      <div className="panel-head">
        <h2>Dataset triage</h2>
        <span className="xs muted">reading each dataset’s diagnosis…</span>
      </div>
      <div className="panel-body stack" style={{ gap: 10 }}>
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="skeleton" style={{ height: 28 }} />
        ))}
      </div>
    </section>
  );
}
