import Link from "next/link";
import { SourceBadge } from "@/components/StatusTags";
import { Icon } from "@/components/Icon";
import { Time } from "@/components/Time";
import type { ReplayList as RL, ReplayRun } from "@/lib/api/types";
import styles from "./replays.module.css";

function RunRow({ r }: { r: ReplayRun }) {
  return (
    <tr data-run={r.run_id} data-status={r.status}>
      <th scope="row">
        <span className="tag tag-neutral">{r.case_id}</span>{" "}
        {r.status === "available" ? <Link href={`/replays/${r.run_id}`}>{r.case_title}</Link> : <span>{r.case_title}</span>}
        <div className="xs muted mono">{r.run_id}</div>
      </th>
      <td><SourceBadge profile={r.profile} /></td>
      <td className="num">{r.seed ?? <span className="unknown">—</span>}</td>
      <td>{r.clock ? <Time iso={r.clock} withDate /> : <span className="unknown">—</span>}</td>
      <td>
        {r.status === "available" ? (
          <span className="small">{r.outcome}</span>
        ) : (
          <span className="tag tag-amber" title={r.blocker ?? undefined}><Icon name="pause" size={11} />Blocked</span>
        )}
        {r.blocker ? <div className="xs muted">{r.blocker}</div> : null}
      </td>
      <td className="xs mono">{r.input_identity.hash ? r.input_identity.hash.replace("sha256:", "").slice(0, 12) : <span className="unknown">no input</span>}</td>
    </tr>
  );
}

export function ReplayList({ data }: { data: RL }) {
  const team = data.runs.filter((r) => r.profile === "team-generated");
  const official = data.runs.filter((r) => r.profile === "official-corrected");
  const legacy = data.runs.filter((r) => r.profile === "legacy");
  const available = team.filter((r) => r.status === "available");
  const healthy = available.find((r) => r.case_id === "A+");
  const m = available.find((r) => r.case_id === "M");

  return (
    <div className="stack">
      <section className="panel" aria-labelledby="cmp-h">
        <div className="panel-head">
          <h2 id="cmp-h">Compare two recovery outcomes</h2>
          <span className="small muted">Runs are aligned at the minute the intended revision was applied.</span>
        </div>
        <div className="panel-body stack">
          {healthy && m ? (
            <p>
              <Link className="btn btn-primary" href={`/replays/compare?left=${healthy.run_id}&right=${m.run_id}`} data-testid="compare-healthy-m">
                Healthy recovery vs persistent retries (M)
              </Link>
            </p>
          ) : null}
          <form action="/replays/compare" method="get" className={styles.compareForm}>
            <div className="field">
              <label htmlFor="cmp-left">Left run</label>
              <select id="cmp-left" name="left" className="select" defaultValue={healthy?.run_id}>
                {available.map((r) => <option key={r.run_id} value={r.run_id}>{r.case_id} · {r.case_title}</option>)}
              </select>
            </div>
            <div className="field">
              <label htmlFor="cmp-right">Right run</label>
              <select id="cmp-right" name="right" className="select" defaultValue={m?.run_id}>
                {available.map((r) => <option key={r.run_id} value={r.run_id}>{r.case_id} · {r.case_title}</option>)}
              </select>
            </div>
            <button type="submit" className="btn">Compare</button>
          </form>
        </div>
      </section>

      <section className="panel" aria-labelledby="eval-h">
        <div className="panel-head">
          <h2 id="eval-h">Evaluation on labelled development data</h2>
          <span className="small muted">Each measure has its own denominator. Official labels are unavailable.</span>
        </div>
        <div className="panel-body">
          <table className="table" data-testid="replay-evaluation">
            <thead><tr><th scope="col">Measure</th><th scope="col" className="r">Result</th><th scope="col">Coverage</th><th scope="col">Note</th></tr></thead>
            <tbody>
              {data.evaluation.map((e) => (
                <tr key={e.metric}>
                  <th scope="row">{e.metric}</th>
                  <td className="r num">{e.denominator === 0 ? <span className="unknown">zero denominator</span> : `${e.numerator} / ${e.denominator}`}</td>
                  <td className="small">{e.coverage}</td>
                  <td className="small">{e.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {[
        { title: "Team-generated runs", runs: team, note: "Development fixtures. Establish implementation behavior only; never reported as official results." },
        { title: "Official corrected runs", runs: official, note: data.official_pack === "missing" ? "Official fixture distribution missing: each official check is blocked." : "Official distribution present." },
        { title: "Legacy profile", runs: legacy, note: "Kept separate from corrected inputs." },
      ].map((g) => (
        <section className="panel" key={g.title} aria-label={g.title}>
          <div className="panel-head">
            <h2>{g.title}</h2>
            <span className="small muted">{g.note}</span>
          </div>
          <div className="table-wrap">
            <table className="table" data-testid={`runs-${g.title.split(" ")[0]!.toLowerCase()}`}>
              <thead>
                <tr>
                  <th scope="col">Case</th><th scope="col">Origin</th><th scope="col">Seed</th><th scope="col">Scenario clock</th><th scope="col">Outcome / availability</th><th scope="col">Input hash</th>
                </tr>
              </thead>
              <tbody>{g.runs.map((r) => <RunRow key={r.run_id} r={r} />)}</tbody>
            </table>
          </div>
        </section>
      ))}
    </div>
  );
}
