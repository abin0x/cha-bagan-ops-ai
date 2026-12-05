import type { DjangoOutcome } from "@/lib/django/client";
import styles from "./django.module.css";

/** The backend's answer to a command, word for word: accepted, already applied, or refused with its code. */
export function Outcome({ outcome }: { outcome: DjangoOutcome }) {
  if (outcome.kind === "accepted")
    return (
      <p className={`${styles.outcome} callout ${outcome.replayed ? "callout-unknown" : "callout-green"}`} role="status" data-testid="dj-outcome">
        {outcome.replayed ? "Already applied: the backend had recorded this command." : "Accepted."}
      </p>
    );
  return (
    <div className={`${styles.outcome} callout ${outcome.kind === "refused" ? "callout-amber" : "callout-red"}`} role="alert" data-testid="dj-outcome">
      <code data-testid="dj-error-code">{outcome.code}</code>
      {outcome.status ? ` (HTTP ${outcome.status})` : ""}: {outcome.message}
      {outcome.kind === "refused" && outcome.reasons.length ? (
        <ul style={{ margin: "4px 0 0 16px" }}>
          {outcome.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      ) : null}
      {outcome.kind === "unavailable" ? <span> Retrying is safe.</span> : null}
    </div>
  );
}
