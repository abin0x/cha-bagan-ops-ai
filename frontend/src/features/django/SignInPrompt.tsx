import Link from "next/link";

/** Incidents (and the overview built from them) need a named operator session on the backend. */
export function SignInPrompt({ next, what = "incidents" }: { next: string; what?: string }) {
  return (
    <div className="callout callout-unknown" role="status" data-testid="dj-needs-sign-in">
      <strong>Sign in to see {what}.</strong>
      <p className="small" style={{ margin: "6px 0 10px" }}>The backend shows {what} only to a named SRE, platform engineer or service owner.</p>
      <Link href={`/sign-in?next=${encodeURIComponent(next)}`} className="btn btn-sm btn-primary">Sign in</Link>
    </div>
  );
}
