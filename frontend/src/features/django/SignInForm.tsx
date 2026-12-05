"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { signIn } from "@/lib/django/client";

/** Django form sign-in through the same-origin /operator mapping; the session cookie comes from the backend. */
export function SignInForm() {
  const router = useRouter();
  const next = useSearchParams().get("next");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  return (
    <form
      className="stack"
      style={{ gap: 12 }}
      data-testid="dj-sign-in"
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        const out = await signIn(username.trim(), password);
        setBusy(false);
        if (!out.ok) return setError(out.message);
        router.push(next && next.startsWith("/") && !next.startsWith("//") ? next : "/incidents");
        router.refresh();
      }}
    >
      <div className="field">
        <label htmlFor="si-user">Username</label>
        <input id="si-user" className="input" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required data-testid="dj-username" />
      </div>
      <div className="field">
        <label htmlFor="si-pass">Password</label>
        <input id="si-pass" className="input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required data-testid="dj-password" />
      </div>
      {error ? <p role="alert" className="callout callout-red small" data-testid="dj-sign-in-error">{error}</p> : null}
      <button type="submit" className="btn btn-primary" disabled={busy} data-testid="dj-sign-in-submit">
        {busy ? "Signing in…" : "Sign in"}
      </button>
    </form>
  );
}
