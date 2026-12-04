import Link from "next/link";
import { SourceBadge } from "@/components/ui/StatusTags";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { pctOf } from "@/lib/format";
import type { CompareResult, CompareVerdict, HoldSample } from "@/lib/api/types";
import styles from "./replays.module.css";

function Cell({ s, threshold }: { s: HoldSample | null; threshold: number }) {
  if (!s) return <td className="unknown">outside run</td>;
  if (!s.covered || s.value === null) return <td className={styles.cGap}><span aria-hidden="true">— </span>gap (no sample)</td>;
  const healthy = s.value < threshold;
  return (
    <td className={`num ${healthy ? styles.cOk : styles.cBad}`}>
      <span aria-hidden="true">{healthy ? "✓ " : "✕ "}</span>
      {pctOf(s.value)}
      <span className="visually-hidden">{healthy ? " healthy" : " unhealthy"}</span>
    </td>
  );
}

function Bar({ v, max }: { v: number | null; max: number }) {
  if (v === null) return <span className="unknown xs">—</span>;
  return (
    <span className={styles.bar} title={pctOf(v)}>
      <span style={{ width: `${Math.min(100, (v / max) * 100)}%` }} />
    </span>
  );
}

function Verdict({ v, title }: { v: CompareVerdict | null; title: string }) {
  if (!v) return <div className="unknown">No snapshot.</div>;
  const ok = v.lifecycle === "RESOLVED" || v.closure.startsWith("Eligible");
  return (
    <div className={`${styles.verdict} ${ok ? styles.verdictOk : styles.verdictBad}`} data-testid={`verdict-${title}`}>
      <dl>
        <div><dt>Intended revision applied</dt><dd>{v.revision_applied}</dd></div>
        <div><dt>Cause removed</dt><dd>{v.cause_removed}</dd></div>
        <div><dt>Customer symptom</dt><dd><strong>{v.symptom}</strong></dd></div>
        <div><dt>Hold</dt><dd>{v.hold}</dd></div>
        <div><dt>Closure</dt><dd><strong>{v.closure}</strong></dd></div>
        <div><dt>Lifecycle</dt><dd>{v.lifecycle}</dd></div>
        <div><dt>Next action</dt><dd>{v.next_action}</dd></div>
      </dl>
    </div>
  );
}

export function CompareView({ data }: { data: CompareResult }) {
  const maxRetry = Math.max(0.01, ...data.rows.flatMap((r) => [r.left_retry ?? 0, r.right_retry ?? 0]));
  return (
    <div className="stack" data-testid="compare-view">
      <div className={styles.compareHead}>
        {[{ run: data.left, sync: data.left_sync_at, side: "left" }, { run: data.right, sync: data.right_sync_at, side: "right" }].map(({ run, sync, side }) => (
          <section key={side} className="panel" aria-label={`${side} run`}>
            <div className="panel-head">
              <h2>
                <span className="tag tag-neutral">{run.case_id}</span> {run.case_title}
              </h2>
            </div>
            <div className="panel-body stack">
              <p className="small">
                <SourceBadge profile={run.profile} /> · completed historical run · seed {run.seed ?? "—"} · <Link href={`/replays/${run.run_id}`}>open run</Link>
              </p>
              <p className="small">Applied revision observed at {sync ? <Time iso={sync} tz /> : <span className="unknown">not observed</span>}</p>
              <Verdict v={side === "left" ? data.left_verdict : data.right_verdict} title={side} />
            </div>
          </section>
        ))}
      </div>

      {!data.aligned ? (
        <div className="callout callout-unknown" role="status" data-testid="alignment-unavailable">
          <strong>Alignment unavailable.</strong> {data.alignment_note}
        </div>
      ) : (
        <section className="panel" aria-labelledby="aligned-h">
          <div className="panel-head">
            <h2 id="aligned-h">Aligned at applied revision (offset 0)</h2>
            <span className="small muted">
              {data.alignment_note} Healthy means error rate below {pctOf(data.threshold)} in a covered one-minute interval; {data.required_intervals} consecutive are required.
            </span>
          </div>
          <div className="table-wrap">
            <table className="table" data-testid="aligned-table">
              <thead>
                <tr>
                  <th scope="col">Minute from applied revision</th>
                  <th scope="col" className="r">{data.left.case_id} error rate</th>
                  <th scope="col">{data.left.case_id} retry share</th>
                  <th scope="col" className="r">{data.right.case_id} error rate</th>
                  <th scope="col">{data.right.case_id} retry share</th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r) => (
                  <tr key={r.offset_min} className={r.offset_min === 0 ? styles.syncRow : undefined}>
                    <th scope="row" className="num">
                      {r.offset_min > 0 ? `+${r.offset_min}` : r.offset_min} min {r.offset_min === 0 ? <span className="tag tag-neutral"><Icon name="git" size={11} />applied</span> : null}
                    </th>
                    <Cell s={r.left} threshold={data.threshold} />
                    <td><Bar v={r.left_retry} max={maxRetry} /> <span className="xs num">{r.left_retry === null ? "" : pctOf(r.left_retry)}</span></td>
                    <Cell s={r.right} threshold={data.threshold} />
                    <td><Bar v={r.right_retry} max={maxRetry} /> <span className="xs num">{r.right_retry === null ? "" : pctOf(r.right_retry)}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
