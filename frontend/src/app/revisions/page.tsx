import type { Metadata } from "next";
import { Icon } from "@/components/Icon";
import { ReadFailure } from "@/components/StateMessage";
import { Card, Diff, PageHeader, ui } from "@/components/ui/Page";
import { RevisionFilters } from "@/features/revisions/RevisionFilters";
import { getRevisions } from "@/lib/api/server";
import { dateTimeDhaka } from "@/lib/format";

export const metadata: Metadata = { title: "Revisions" };

const SOURCE: Record<string, string> = { git: "Git", gitops: "GitOps", k8s_audit: "K8s audit", feature_flag: "Feature flag" };

export default async function RevisionsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const repository = typeof sp.repository === "string" ? sp.repository : "";
  const object = typeof sp.object === "string" ? sp.object : "";
  const r = await getRevisions({ repository, object });
  return (
    <div className="stack" data-testid="revisions-page">
      <PageHeader
        title="Revisions"
        description="Configuration changes from Git, GitOps, the Kubernetes audit log and feature flags, with author, message and timing. Recent human and emergency changes are what the safety guards protect."
        endpoints={["GET /revisions"]}
      />
      {!r.ok ? (
        <ReadFailure result={r} what="revisions" />
      ) : (
        <>
          <RevisionFilters repositories={r.data.repositories} />
          <div className={ui.grid4}>
            {(["git", "gitops", "k8s_audit", "feature_flag"] as const).map((s) => (
              <div key={s} className={ui.metric}>
                <span className={ui.metricLabel}>{SOURCE[s]}</span>
                <span className={ui.metricValue}>{r.data.revisions.filter((x) => x.source === s).length}</span>
                <span className={ui.metricFoot}>{s === "git" ? `${r.data.revisions.filter((x) => x.source === s && x.is_emergency).length} emergency` : "in view"}</span>
              </div>
            ))}
          </div>
          <Card title={`${r.data.revisions.length} of ${r.data.total} changes`} subtitle="Newest first. Times in UTC+6." flush testId="revision-table">
            {r.data.revisions.length === 0 ? (
              <p className={ui.empty}>No change matches these filters.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">When</th>
                      <th scope="col">Object and field</th>
                      <th scope="col">Change</th>
                      <th scope="col">Author</th>
                      <th scope="col">Message</th>
                    </tr>
                  </thead>
                  <tbody>
                    {r.data.revisions.map((v) => (
                      <tr key={`${v.id}:${v.scenarios.join("")}:${v.field ?? ""}:${v.committed_at}`} data-revision={v.id}>
                        <td className="num small" style={{ whiteSpace: "nowrap" }}>
                          {dateTimeDhaka(v.committed_at, false)}
                          {v.synced_at ? <div className="xs muted">synced {dateTimeDhaka(v.synced_at, true).slice(-8)}</div> : null}
                          <div style={{ marginTop: 4 }}><span className="tag tag-neutral">{SOURCE[v.source] ?? v.source}</span></div>
                          <div className="xs muted mono">{v.repository}</div>
                        </td>
                        <th scope="row" style={{ fontWeight: 400, minWidth: 260, maxWidth: 380, overflowWrap: "anywhere" }}>
                          <div className="mono small">{v.object ?? v.path ?? "—"}</div>
                          {v.field ? <div className="xs muted mono">{v.field}</div> : null}
                          <div className="xs muted mono">{v.id} · scenario{v.scenarios.length > 1 ? "s" : ""} {v.scenarios.join(", ")}</div>
                        </th>
                        <td style={{ whiteSpace: "nowrap" }}>{v.previous_value !== null || v.current_value !== null ? <Diff from={v.previous_value} to={v.current_value} /> : <span className="xs muted">—</span>}</td>
                        <td className="small" style={{ overflowWrap: "anywhere", minWidth: 200, maxWidth: 240 }}>
                          <span className="row" style={{ gap: 4 }}>
                            <Icon name={v.human ? "user" : "bot"} size={12} />
                            {v.author ?? "unknown"}
                          </span>
                          {v.commit_sha ? <div className="xs mono muted">{v.commit_sha}</div> : null}
                        </td>
                        <td className="small" style={{ minWidth: 200 }}>
                          {v.is_emergency ? <span className="tag tag-red" style={{ marginRight: 4 }}>Emergency</span> : null}
                          {v.message ?? <span className="muted">—</span>}
                          {v.change_record ? <div className="xs muted">Change record {v.change_record}</div> : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
