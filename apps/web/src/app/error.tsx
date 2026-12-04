"use client";

import { RouteState } from "@/components/RouteState";

export default function ErrorBoundary({ reset }: { reset: () => void }) {
  return (
    <>
      <RouteState title="Workspace could not load" description="The last request failed. Retry to read the workspace again." />
      <button type="button" className="retry-route" onClick={reset}>Retry read</button>
    </>
  );
}
