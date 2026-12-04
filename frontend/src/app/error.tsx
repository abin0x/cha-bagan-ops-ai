"use client";

export default function RouteError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <div className="callout callout-red" role="alert" style={{ maxWidth: 720 }}>
      <strong>This view failed to render.</strong>
      <p className="small">
        No command was sent. {error.digest ? <span className="mono">ref {error.digest}</span> : null}
      </p>
      <button type="button" className="btn btn-sm" onClick={reset} style={{ marginTop: 8 }}>
        Try again
      </button>
    </div>
  );
}
