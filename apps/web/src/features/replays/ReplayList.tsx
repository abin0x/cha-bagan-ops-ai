import Link from "next/link";
import { ArrowDownUp, ArrowRight, Clock3, FlaskConical } from "lucide-react";
import { dhakaTime, scopedHref, type ReplayRun, type ViewMode } from "./model";
import styles from "./Replays.module.css";

export interface ReplayFilters {
  case?: string;
  profile?: string;
  seed?: string;
  clock?: string;
}

function unique(values: (string | null)[]) {
  return [...new Set(values.filter((value): value is string => value !== null))];
}

export function ReplayList({ runs, mode, filters = {} }: { runs: ReplayRun[]; mode: ViewMode; filters?: ReplayFilters }) {
  const profile = filters.profile ?? (mode === "fixture" ? "team-generated" : "");
  const selected = runs.filter((run) =>
    (!filters.case || run.caseId === filters.case)
    && (!profile || run.profile === profile)
    && (!filters.seed || run.seed === filters.seed)
    && (!filters.clock || run.evaluationTime === filters.clock),
  );
  const profiles = unique(runs.map((run) => run.profile));
  const cases = unique(runs.map((run) => run.caseId)).sort();
  const seeds = unique(runs.map((run) => run.seed)).sort((left, right) => Number(left) - Number(right));
  const clocks = unique(runs.map((run) => run.evaluationTime)).sort();
  const blocked = runs.filter((run) => run.status === "blocked").length;
  const compareHref = scopedHref("/replays/compare", mode, { left: "healthy", right: "m" });

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <div>
          <h1>Replays</h1>
          <p>Inspect recorded incident decisions and compare payment recovery after a repair.</p>
        </div>
        <Link href={compareHref} className={styles.primaryButton}><ArrowDownUp size={17} /> Compare recovery</Link>
      </header>

      <section className={styles.featureCard} aria-labelledby="replay-comparison">
        <div className={styles.featureIcon}><FlaskConical size={21} aria-hidden="true" /></div>
        <div>
          <h2 id="replay-comparison">Healthy recovery versus persistent retries</h2>
          <p>Compare the payment holds at the moment each intended revision synchronized.</p>
        </div>
        <Link className={styles.textLink} href={compareHref}>Open comparison <ArrowRight size={16} /></Link>
      </section>

      <section className={styles.panel} aria-labelledby="available-runs">
        <div className={styles.panelHeader}>
          <div><h2 id="available-runs">Available runs</h2><p>Choose a recorded input and evaluation clock.</p></div>
          <span className={styles.statusPill} data-tone="neutral">{runs.length - blocked} recorded · {blocked} blocked</span>
        </div>
        <form action="/replays" method="get" className={styles.filters}>
          {mode === "fixture" && <input type="hidden" name="mode" value="fixture" />}
          <label>Case
            <select name="case" defaultValue={filters.case ?? ""}>
              <option value="">All cases</option>
              {cases.map((item) => <option key={item} value={item}>{item === "Verified recovery" ? item : `Case ${item}`}</option>)}
            </select>
          </label>
          <label>Source profile
            <select name="profile" defaultValue={profile}>
              <option value="">All profiles</option>
              {profiles.map((item) => <option key={item} value={item}>{item}</option>)}
            </select>
          </label>
          <label>Seed
            <select name="seed" defaultValue={filters.seed ?? ""}>
              <option value="">Any seed</option>
              {seeds.map((seed) => <option key={seed} value={seed}>{seed}</option>)}
            </select>
          </label>
          <label>Evaluation time
            <select name="clock" defaultValue={filters.clock ?? ""}>
              <option value="">Any evaluation time</option>
              {clocks.map((clock) => <option key={clock} value={clock}>{dhakaTime(clock)}</option>)}
            </select>
          </label>
          <button className={styles.secondaryButton}>Apply filters</button>
        </form>
        {selected.length > 0 ? (
          <div className={styles.tableScroll} role="region" aria-label="Scrollable replay index" tabIndex={0}>
            <table className={styles.table}>
              <thead>
                <tr><th scope="col">Run</th><th scope="col">Source profile</th><th scope="col">Input</th><th scope="col">Seed</th><th scope="col">Evaluation time</th></tr>
              </thead>
              <tbody>
                {selected.map((run) => (
                  <tr key={run.id}>
                    <th scope="row">
                      <Link className={styles.runLink} href={scopedHref(`/replays/${encodeURIComponent(run.id)}`, mode)}>
                        <span className={styles.runCode}>{run.caseId}</span>
                        <span>{run.title}<small>{run.description}</small></span>
                        <ArrowRight size={16} aria-hidden="true" />
                      </Link>
                    </th>
                    <td>{run.profile}</td>
                    <td><span className={styles.statusPill} data-tone={run.status === "blocked" ? "amber" : "green"}>{run.status === "blocked" ? "Blocked" : "Available"}</span></td>
                    <td className={styles.mono}>{run.seed ?? "Unknown"}</td>
                    <td className={styles.clockCell}><Clock3 size={14} aria-hidden="true" />{dhakaTime(run.evaluationTime)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className={styles.empty}>
            <h3>{runs.length ? "No matching runs" : "No replay runs published"}</h3>
            <p>{runs.length ? "Choose a wider case, profile, seed or clock scope." : "The replay service has returned an empty index."}</p>
            {runs.length > 0 && <Link className={styles.textLink} href={scopedHref("/replays", mode)}>Reset filters</Link>}
          </div>
        )}
        {blocked > 0 && (
          <div className={styles.panelFoot}>
            <span>The official corrected input is unavailable for {blocked} {blocked === 1 ? "run" : "runs"}.</span>
            <Link href={scopedHref("/replays", mode, { profile: "official corrected" })} className={styles.textLink}>View blocked runs <ArrowRight size={15} /></Link>
          </div>
        )}
      </section>
    </div>
  );
}
