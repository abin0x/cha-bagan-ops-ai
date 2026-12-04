"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState, useTransition } from "react";
import { ui } from "@/components/ui/Page";
import styles from "./audit.module.css";

export function AuditControls({ types }: { types: string[] }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [entity, setEntity] = useState(params.get("entity") ?? "");
  const [pending, start] = useTransition();
  const go = (patch: Record<string, string>) => {
    const next = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    start(() => router.replace(`${pathname}?${next.toString()}`, { scroll: false }));
  };
  return (
    <div className={ui.toolbar} aria-busy={pending}>
      <form
        className={styles.lookup}
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          go({ entity: entity.trim() });
        }}
      >
        <label htmlFor="audit-entity" className="small muted">Entity history</label>
        <input id="audit-entity" className="input mono" value={entity} onChange={(e) => setEntity(e.target.value)} placeholder="INC-2042 · PLAN-INC-2042-1 · EFF-… · SLO · AGENT" data-testid="audit-entity" />
        <button type="submit" className="btn btn-sm">Look up</button>
        {params.get("entity") ? (
          <button type="button" className="btn btn-quiet btn-sm" onClick={() => { setEntity(""); go({ entity: "" }); }}>Clear</button>
        ) : null}
      </form>
      {!params.get("entity") ? (
        <>
          <label>
            Type
            <select className="select" value={params.get("type") ?? ""} onChange={(e) => go({ type: e.target.value })} data-testid="audit-type">
              <option value="">All</option>
              {types.map((t) => (
                <option key={t} value={t}>{t}.*</option>
              ))}
            </select>
          </label>
          <label>
            Actor
            <select className="select" value={params.get("actor") ?? ""} onChange={(e) => go({ actor: e.target.value })}>
              <option value="">Anyone</option>
              <option value="human">Humans</option>
              <option value="agent">Agent</option>
              <option value="system">System</option>
            </select>
          </label>
        </>
      ) : null}
      {pending ? <span className="xs muted">Loading…</span> : null}
    </div>
  );
}
