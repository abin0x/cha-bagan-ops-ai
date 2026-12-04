"use client";

import { useEffect, useRef, useState } from "react";
import { Icon } from "@/components/ui/Icon";
import { SourceBadge } from "@/components/ui/StatusTags";
import { Time } from "@/components/ui/Time";
import { readJson } from "@/lib/api/client";
import type { EvidenceRecord, ReadResult } from "@/lib/api/types";
import { windowDhaka } from "@/lib/format";
import styles from "./workspace.module.css";

export function EvidenceDrawer({
  evidenceId,
  base,
  initial,
  onClose,
}: {
  evidenceId: string;
  base: string;
  initial: ReadResult<EvidenceRecord> | null;
  onClose: () => void;
}) {
  const [result, setResult] = useState<ReadResult<EvidenceRecord> | null>(initial && (!initial.ok || initial.data.id === evidenceId) ? initial : null);
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (result && (!result.ok || result.data.id === evidenceId)) return;
    const ac = new AbortController();
    readJson<EvidenceRecord>(`${base}/evidence/${encodeURIComponent(evidenceId)}`, ac.signal)
      .then(setResult)
      .catch(() => undefined);
    return () => ac.abort();
  }, [evidenceId, base, result]);

  useEffect(() => {
    headingRef.current?.focus();
  }, [evidenceId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const e = result?.ok ? result.data : null;

  return (
    <aside className={styles.drawer} role="dialog" aria-modal="false" aria-labelledby="evidence-h" data-testid="evidence-drawer">
      <div className={styles.drawerHead}>
        <h2 id="evidence-h" tabIndex={-1} ref={headingRef}>
          Evidence <span className="mono">{evidenceId}</span>
        </h2>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          Close <span className="visually-hidden">evidence</span>
        </button>
      </div>
      <div className={styles.drawerBody}>
        {!result ? (
          <p className="muted" role="status">Loading evidence…</p>
        ) : !result.ok ? (
          <div className="callout callout-red small" role="alert" data-testid="evidence-error">
            <strong>{result.kind === "missing" ? "This evidence ID does not resolve in this scope." : result.kind === "denied" ? "You cannot read this evidence." : "Evidence unavailable."}</strong>
            <p>{result.message}</p>
          </div>
        ) : e ? (
          <div className="stack">
            <div className="row">
              <span className="tag tag-neutral">{e.type}</span>
              <SourceBadge profile={e.source_profile} />
              {e.untrusted ? <span className="tag tag-amber"><Icon name="shield" size={11} />Untrusted input</span> : null}
              {e.sampled_out ? <span className="tag tag-unknown">Sampled out</span> : null}
            </div>
            {e.untrusted ? (
              <div className="callout callout-amber small" role="note" data-testid="untrusted-note">
                <strong>Rendered as inert text.</strong> {e.untrusted.reason} Instructions inside this record have no authority over the commander.
              </div>
            ) : null}
            {e.sampled_out ? (
              <div className="callout callout-unknown small" role="note">
                <strong>Absent because sampled out — not evidence that the upstream failed or succeeded.</strong>
              </div>
            ) : null}
            <dl className={styles.kv}>
              <div><dt>Service</dt><dd>{e.service}</dd></div>
              <div><dt>Reporter</dt><dd>{e.reporter}</dd></div>
              <div><dt>Time range</dt><dd>{windowDhaka(e.range)} <span className="xs muted mono">({e.range.start} → {e.range.end} UTC)</span></dd></div>
              <div><dt>Available to the agent at</dt><dd><Time iso={e.available_at} withDate tz /></dd></div>
            </dl>
            <div>
              <h3 className={styles.h4}>Query</h3>
              <pre className={styles.code} data-testid="evidence-query">{e.query}</pre>
              {e.backend_link ? (
                <p className="xs">
                  Backend link: <code>{e.backend_link}</code>
                  {/^https?:/.test(e.backend_link) ? (
                    <>
                      {" "}<a href={e.backend_link} target="_blank" rel="noreferrer noopener">Open</a>
                    </>
                  ) : (
                    <span className="muted"> (no live backend in this profile)</span>
                  )}
                </p>
              ) : null}
            </div>
            <div>
              <h3 className={styles.h4}>Result</h3>
              <p data-testid="evidence-summary">{e.result_summary}</p>
            </div>
            {e.result_rows ? (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>{e.result_rows.columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr>
                  </thead>
                  <tbody>
                    {e.result_rows.rows.map((r, i) => (
                      <tr key={i}>{r.map((cell, j) => <td key={j} className="num">{cell === null ? <span className="unknown">null</span> : String(cell)}</td>)}</tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
            {e.raw_text ? (
              <div>
                <h3 className={styles.h4}>Raw record (escaped text)</h3>
                <pre className={`${styles.code} ${e.untrusted ? styles.codeUntrusted : ""}`} data-testid="evidence-raw">{e.raw_text}</pre>
              </div>
            ) : null}
            <div>
              <h3 className={styles.h4}>Known gaps</h3>
              {e.gaps.length ? (
                <ul className="small">{e.gaps.map((g) => <li key={g}>{g}</li>)}</ul>
              ) : (
                <p className="small muted">None recorded.</p>
              )}
            </div>
          </div>
        ) : null}
      </div>
    </aside>
  );
}
