import type { Metadata } from "next";
import { chooseDataset, DatasetPicker } from "@/components/DatasetPicker";
import { ReadFailure } from "@/components/StateMessage";
import { Card, Diff, PageHeader } from "@/components/ui/Page";
import { getContractRevisions } from "@/lib/api/server";
import { dateTimeDhaka } from "@/lib/format";

export const metadata: Metadata = { title: "Revisions" };

export default async function RevisionsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const choice = await chooseDataset(sp);
  const object = typeof sp.object === "string" ? sp.object.trim() : "";
  // The unfiltered list names the objects to choose from; the filter itself runs on the backend.
  const [all, r] = choice.dataset
    ? await Promise.all([getContractRevisions(choice.dataset), object ? getContractRevisions(choice.dataset, object) : null])
    : [null, null];
  const shown = r ?? all;
  const objects = all?.ok ? [...new Set(all.data.revisions.map((v) => v.object))].sort() : [];

  return (
    <div className="stack" data-testid="revisions-page">
      <PageHeader
        title="Revisions"
        description="Configuration revisions in Git for the selected dataset, with author, message and commit, merge and sync times. Recent human and emergency changes are what the safety guards protect."
        endpoints={["GET /revisions?dataset={id}&object={Kind/name}"]}
      />
      <DatasetPicker action="/revisions" choice={choice}>
        <label>
          Object
          <select className="select" name="object" defaultValue={object} data-testid="rev-object">
            <option value="">All objects</option>
            {object && !objects.includes(object) ? <option value={object}>{object}</option> : null}
            {objects.map((o) => (
              <option key={o} value={o}>
                {o}
              </option>
            ))}
          </select>
        </label>
      </DatasetPicker>
      {!shown ? (
        <p className="small muted">The backend lists no dataset.</p>
      ) : !shown.ok ? (
        <ReadFailure result={shown} what={`revisions for ${choice.dataset}`} />
      ) : (
        <Card
          title={`${shown.data.total} revision${shown.data.total === 1 ? "" : "s"}${object ? ` of ${object}` : ""}`}
          subtitle={`${shown.data.dataset_id} · the 30 days before the decision time, oldest first · times in UTC+6`}
          flush
          testId="revision-table"
        >
          {shown.data.revisions.length === 0 ? (
            <p className="small muted" style={{ padding: 16 }}>
              No revision matches.
            </p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Committed</th>
                    <th scope="col">Object and field</th>
                    <th scope="col">Change</th>
                    <th scope="col">Author</th>
                    <th scope="col">Message</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.data.revisions.map((v) => (
                    <tr key={v.id} data-revision={v.id}>
                      <td className="num small" style={{ whiteSpace: "nowrap" }}>
                        {v.committed_at ? dateTimeDhaka(v.committed_at, true) : "unknown"}
                        {v.merged_at ? <div className="xs muted">merged {dateTimeDhaka(v.merged_at, true).slice(-8)}</div> : null}
                        {v.synced_at ? <div className="xs muted">synced {dateTimeDhaka(v.synced_at, true).slice(-8)}</div> : null}
                        <div className="xs muted mono">{v.repository}</div>
                      </td>
                      <th scope="row" style={{ fontWeight: 400, minWidth: 260, maxWidth: 380, overflowWrap: "anywhere" }}>
                        <div className="mono small">{v.object}</div>
                        {v.field ? <div className="xs muted mono">{v.field}</div> : null}
                        <div className="xs muted mono">
                          {v.id}
                          {v.path ? ` · ${v.path}` : ""}
                        </div>
                      </th>
                      <td style={{ whiteSpace: "nowrap" }}>
                        {v.previous_value !== null || v.current_value !== null ? <Diff from={v.previous_value} to={v.current_value} /> : <span className="xs muted">—</span>}
                      </td>
                      <td className="small" style={{ overflowWrap: "anywhere", minWidth: 200, maxWidth: 240 }}>
                        {v.author ?? <span className="muted">unknown</span>}
                        {v.commit_sha ? <div className="xs mono muted">{v.commit_sha}</div> : null}
                      </td>
                      <td className="small" style={{ minWidth: 200 }}>
                        {v.is_emergency ? (
                          <span className="tag tag-red" style={{ marginRight: 4 }}>
                            Emergency
                          </span>
                        ) : null}
                        {v.message ?? <span className="muted">—</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
