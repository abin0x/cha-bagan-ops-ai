import Link from "next/link";

/** Incidents need a named operator session on the backend. */
export function SignInPrompt({ next }: { next: string }) {
  return (
    <div className="callout callout-unknown" role="status" data-testid="dj-needs-sign-in">
      <strong>Sign in to see incidents.</strong>
      <p className="small" style={{ margin: "6px 0 10px" }}>The backend shows incidents only to a named SRE, platform engineer or service owner.</p>
      <Link href={`/sign-in?next=${encodeURIComponent(next)}`} className="btn btn-sm btn-primary">Sign in</Link>
    </div>
  );
}
