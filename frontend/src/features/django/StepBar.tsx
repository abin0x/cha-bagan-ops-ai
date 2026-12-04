import type { DjangoStatus } from "@/lib/django/types";
import styles from "./django.module.css";

/** Lifecycle statuses in order (docs/architecture/lifecycle.md). The backend sends the status; we only place it. */
const STEPS: { status: DjangoStatus; label: string }[] = [
  { status: "ATTRIBUTING", label: "Attributing" },
  { status: "ATTRIBUTED", label: "Attributed" },
  { status: "PLANNING", label: "Planning" },
  { status: "AWAITING_APPROVAL", label: "Awaiting approval" },
  { status: "EXECUTING", label: "Executing" },
  { status: "VERIFYING", label: "Verifying" },
  { status: "RESOLVED", label: "Resolved" },
];

/** Off-path statuses shown on the step they interrupt. */
const FLAGGED: Partial<Record<DjangoStatus, DjangoStatus>> = { NEEDS_REVIEW: "ATTRIBUTED", ESCALATED: "EXECUTING" };

export const STATUS_LABEL: Record<DjangoStatus, string> = {
  ATTRIBUTING: "Attributing",
  ATTRIBUTED: "Attributed",
  NEEDS_REVIEW: "Needs review",
  PLANNING: "Planning",
  AWAITING_APPROVAL: "Awaiting approval",
  EXECUTING: "Executing",
  VERIFYING: "Verifying",
  RESOLVED: "Resolved",
  ESCALATED: "Escalated",
};

export function StatusTag({ status }: { status: DjangoStatus | null }) {
  if (!status) return <span className="tag tag-neutral">No incident</span>;
  const tone = status === "RESOLVED" ? "tag-green" : status === "NEEDS_REVIEW" || status === "ESCALATED" ? "tag-amber" : "tag-neutral";
  return <span className={`tag ${tone}`} data-testid="dj-status">{STATUS_LABEL[status] ?? status}</span>;
}

export function StepBar({ status, phase }: { status: DjangoStatus | null; phase: string }) {
  const anchor = status ? (FLAGGED[status] ?? status) : null;
  const at = STEPS.findIndex((s) => s.status === anchor);
  const flagged = status ? status in FLAGGED : false;
  return (
    <div data-testid="dj-steps">
      <ol className={styles.steps} aria-label="Lifecycle">
        {STEPS.map((s, i) => {
          const done = at >= 0 && (i < at || (i === at && status === "RESOLVED"));
          const now = i === at && status !== "RESOLVED";
          const cls = [styles.step, done ? styles.stepDone : "", now ? styles.stepNow : "", now && flagged ? styles.stepFlag : ""].join(" ");
          return (
            <li key={s.status} className={cls} aria-current={now ? "step" : undefined}>
              {now && flagged && status ? STATUS_LABEL[status] : s.label}
            </li>
          );
        })}
      </ol>
      <p className={styles.phase}>
        Phase <code className="tag tag-neutral" data-testid="dj-phase">{phase}</code>
      </p>
    </div>
  );
}
