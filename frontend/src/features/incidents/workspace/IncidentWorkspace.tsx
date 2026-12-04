"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AttributionTag, LifecycleTag, SeverityTag, SourceBadge } from "@/components/ui/StatusTags";
import { Icon } from "@/components/ui/Icon";
import { Time } from "@/components/ui/Time";
import { readJson } from "@/lib/api/client";
import type { EvidenceRecord, IncidentDetail, ReadResult } from "@/lib/api/types";
import { WorkspaceContext, type WorkspaceCtx } from "./context";
import { DecisionPanel } from "./DecisionPanel";
import { EvidenceDrawer } from "./EvidenceDrawer";
import { FindingsPanel } from "./FindingsPanel";
import { AlertLinks, HistoryPanel } from "./HistoryPanel";
import { ImpactPanel } from "./ImpactPanel";
import { VerificationPanel } from "./VerificationPanel";
import { WorkflowSteps } from "./WorkflowSteps";
import styles from "./workspace.module.css";

const POLL_MS = 5000;

interface LiveState {
  detail: IncidentDetail;
  lastOkAt: string;
  error: { kind: string; message: string; at: string } | null;
}

/**
 * One renderer for live incidents and read-only replay snapshots. In live mode
 * it runs one bounded refresh loop while the tab is visible, cancels
 * overlapping reads and never accepts an older event sequence.
 */
export function IncidentWorkspace({
  initial,
  fetchedAt,
  initialEvidence,
  mode,
  replayRunId,
  upToSeq,
  upToStep,
}: {
  initial: IncidentDetail;
  fetchedAt: string;
  initialEvidence: ReadResult<EvidenceRecord> | null;
  mode: "live" | "replay";
  replayRunId?: string;
  upToSeq?: number;
  upToStep?: number;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const evidenceId = params.get("evidence");
  const readOnly = mode === "replay" || initial.read_only;

  const [state, setState] = useState<LiveState>({ detail: initial, lastOkAt: fetchedAt, error: null });
  const [now, setNow] = useState(() => Date.parse(fetchedAt));
  const abortRef = useRef<AbortController | null>(null);
  const reqSeq = useRef(0);
  const appliedSeq = useRef(0);
  const openedInApp = useRef(false);
  const opener = useRef<HTMLElement | null>(null);

  // A new server render (navigation, router.refresh) supersedes local state only if not older.
  const [prevInitial, setPrevInitial] = useState(initial);
  if (initial !== prevInitial) {
    setPrevInitial(initial);
    if (initial.version >= state.detail.version) setState({ detail: initial, lastOkAt: fetchedAt, error: null });
  }

  const refresh = useCallback(async () => {
    if (readOnly) return;
    abortRef.current?.abort();
    const ac = new AbortController();
    abortRef.current = ac;
    const mySeq = ++reqSeq.current;
    let r: ReadResult<IncidentDetail>;
    try {
      r = await readJson<IncidentDetail>(`/incidents/${encodeURIComponent(initial.id)}`, ac.signal);
    } catch {
      return; // aborted by a newer read
    }
    if (mySeq < appliedSeq.current) return; // an older read finished late
    appliedSeq.current = mySeq;
    if (r.ok) {
      const data = r.data;
      setState((s) => (data.version >= s.detail.version ? { detail: data, lastOkAt: r.fetchedAt, error: null } : s));
    } else {
      setState((s) => ({ ...s, error: { kind: r.kind, message: r.message, at: r.fetchedAt } }));
    }
  }, [initial.id, readOnly]);

  useEffect(() => {
    if (readOnly) return;
    let timer: ReturnType<typeof setInterval> | null = null;
    const start = () => {
      if (timer || document.visibilityState !== "visible") return;
      timer = setInterval(() => {
        setNow(Date.now());
        void refresh();
      }, POLL_MS);
    };
    const stop = () => {
      if (timer) clearInterval(timer);
      timer = null;
      abortRef.current?.abort();
    };
    const onVis = () => {
      if (document.visibilityState === "visible") {
        void refresh();
        start();
      } else stop();
    };
    start();
    document.addEventListener("visibilitychange", onVis);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [refresh, readOnly]);

  const openEvidence = useCallback(
    (id: string) => {
      opener.current = document.activeElement as HTMLElement | null;
      const next = new URLSearchParams(params.toString());
      next.set("evidence", id);
      openedInApp.current = true;
      router.push(`${pathname}?${next.toString()}`, { scroll: false });
    },
    [params, pathname, router],
  );

  const closeEvidence = useCallback(() => {
    if (openedInApp.current) {
      openedInApp.current = false;
      router.back();
    } else {
      const next = new URLSearchParams(params.toString());
      next.delete("evidence");
      const s = next.toString();
      router.replace(s ? `${pathname}?${s}` : pathname, { scroll: false });
    }
    const el = opener.current;
    setTimeout(() => el?.focus?.(), 50);
  }, [params, pathname, router]);

  const d = state.detail;
  const evidenceBase = mode === "replay" && replayRunId ? `/replays/${encodeURIComponent(replayRunId)}` : `/incidents/${encodeURIComponent(d.id)}`;
  const ctx: WorkspaceCtx = useMemo(() => ({ incident: d, readOnly, evidenceBase, openEvidence, refresh }), [d, readOnly, evidenceBase, openEvidence, refresh]);

  const staleMs = now - Date.parse(state.lastOkAt);

  return (
    <WorkspaceContext.Provider value={ctx}>
      <div className={styles.workspace} data-testid="incident-workspace" data-version={d.version}>
        <header className={styles.header} data-testid="incident-header">
          <div className={styles.headerMain}>
            <p className="mono small muted">
              {d.id}
              {d.case_label ? ` · scenario ${d.case_label}` : ""} · {d.environment} · clock <Time iso={d.scenario_clock} withDate tz />
            </p>
            <h1 className={styles.title}>{d.title}</h1>
            <p className="small">
              <strong>{d.journey}</strong> · {d.scope.service}
              {d.scope.merchant ? ` · merchant ${d.scope.merchant}` : ""}
              {d.scope.routes?.length ? ` · routes ${d.scope.routes.join(", ")}` : ""}
            </p>
            {d.headline ? (
              <p className={styles.headline} data-testid="headline">
                <span className="num">{d.headline.numerator.toLocaleString("en-US")}</span> of <span className="num">{d.headline.denominator.toLocaleString("en-US")}</span> {d.headline.label}
              </p>
            ) : null}
          </div>
          <dl className={styles.headerFacts}>
            <div><dt>Impact severity</dt><dd><SeverityTag severity={d.severity} /></dd></div>
            <div><dt>Lifecycle</dt><dd><LifecycleTag lifecycle={d.lifecycle} /></dd></div>
            <div><dt>Attribution</dt><dd><AttributionTag attribution={d.attribution} /></dd></div>
            <div><dt>Owner</dt><dd>{d.owner?.name ?? <span className="unknown">unassigned</span>}</dd></div>
            <div><dt>Last observation</dt><dd><Time iso={d.last_observation_at} tz /></dd></div>
            <div><dt>Source</dt><dd><SourceBadge profile={d.source_profile} /></dd></div>
            <div>
              <dt>{readOnly ? "Mode" : "Freshness"}</dt>
              <dd data-testid="freshness">
                {readOnly ? (
                  <span className="tag tag-neutral">Historical replay · read-only</span>
                ) : state.error ? (
                  <span className="tag tag-red" role="status"><Icon name="alert" size={11} />Stale: refresh failed at <Time iso={state.error.at} /> — showing data from <Time iso={state.lastOkAt} /></span>
                ) : staleMs > 3 * POLL_MS ? (
                  <span className="tag tag-amber">Paused · last refresh <Time iso={state.lastOkAt} /></span>
                ) : (
                  <span className="tag tag-green">Live · event #{d.version} · refreshed <Time iso={state.lastOkAt} /></span>
                )}
              </dd>
            </div>
          </dl>
        </header>

        <WorkflowSteps lifecycle={d.lifecycle} attribution={d.attribution} next={d.next_decision || null} />

        <div className={styles.grid}>
          <div className={styles.areaImpact}>
            <ImpactPanel impact={d.impact} />
          </div>
          <div className={styles.areaDecision}>
            <DecisionPanel incident={d} />
          </div>
          <div className={styles.areaFindings}>
            <FindingsPanel findings={d.findings} />
            <AlertLinks incident={d} />
          </div>
          <div className={styles.areaVerify}>
            <VerificationPanel incident={d} />
          </div>
          <div className={styles.areaHistory}>
            <HistoryPanel incident={d} upToSeq={upToSeq} upToStep={upToStep} />
          </div>
        </div>

        {evidenceId ? <EvidenceDrawer key={evidenceId} evidenceId={evidenceId} base={evidenceBase} initial={initialEvidence} onClose={closeEvidence} /> : null}
      </div>
    </WorkspaceContext.Provider>
  );
}
