"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState, useTransition } from "react";
import { ui } from "@/components/ui/Page";

export function RevisionFilters({ repositories }: { repositories: string[] }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [object, setObject] = useState(params.get("object") ?? "");
  const [pending, start] = useTransition();
  const go = (k: string, v: string) => {
    const next = new URLSearchParams(params.toString());
    if (v) next.set(k, v);
    else next.delete(k);
    start(() => router.replace(`${pathname}?${next.toString()}`, { scroll: false }));
  };
  return (
    <form
      className={ui.toolbar}
      role="search"
      aria-busy={pending}
      onSubmit={(e) => {
        e.preventDefault();
        go("object", object.trim());
      }}
    >
      <label>
        Repository
        <select className="select" value={params.get("repository") ?? ""} onChange={(e) => go("repository", e.target.value)} data-testid="rev-repo">
          <option value="">All sources</option>
          {repositories.map((r) => (
            <option key={r} value={r}>{r}</option>
          ))}
        </select>
      </label>
      <label>
        Object
        <input className="input" value={object} onChange={(e) => setObject(e.target.value)} placeholder="e.g. ledger-service" data-testid="rev-object" />
      </label>
      <button type="submit" className="btn btn-sm">Filter</button>
      {pending ? <span className="xs muted">Loading…</span> : null}
    </form>
  );
}
