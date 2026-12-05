import type { DjangoHistoryEvent } from "@/lib/django/types";

/** Plain names for the backend's event types (adapters/persistence/handoff.py and recovery.py). */
export const EVENT_LABEL: Record<string, string> = {
  investigation_queued: "Investigation started",
  investigation_escalated: "Sol fallback queued",
  measurement_completed: "Investigator measurement completed",
  finding_admitted: "Finding admitted to planning",
  reasoning_started: "Reasoning started",
  reasoning_succeeded: "Reasoning finished",
  reasoning_finished: "Reasoning finished",
  reasoning_failed: "Reasoning failed",
  finding_reviewed: "Finding reviewed",
  controlled_pr_requested: "Released to Git",
  controlled_pr_opened: "Pull request opened",
  h2_merge_approved: "Merge approved",
  controlled_ci_checked: "CI checked",
  controlled_effect_admitted: "Merge admitted",
  controlled_pr_merged: "Pull request merged",
  controlled_application_observed: "Waiting for the applied revision",
  controlled_revision_observed: "Revision applied",
  controlled_recovery_measured: "Recovery minute measured",
  controlled_recovery_held: "Recovery held",
  operator_takeover_changed: "Takeover changed",
  verification_acknowledged: "Verification acknowledged",
  incident_closed: "Incident closed",
};

export const eventLabel = (type: string) => EVENT_LABEL[type] ?? type.replaceAll("_", " ");

export type Tone = "good" | "warn" | "info";

type Rec = Record<string, unknown>;
const rec = (x: unknown): Rec => (x && typeof x === "object" && !Array.isArray(x) ? (x as Rec) : {});
const str = (x: unknown) => (typeof x === "string" && x ? x : null);

/**
 * One line for a toast, read straight from the event payload. Nothing is computed: the counter,
 * statuses and ids are the backend's own values.
 */
export function describeEvent(e: DjangoHistoryEvent): { title: string; detail: string | null; tone: Tone } {
  const p = rec(e.payload);
  const phase = rec(p.lifecycle).phase;
  const where = typeof phase === "string" ? `Phase ${phase}` : null;
  switch (e.type) {
    case "controlled_ci_checked": {
      const status = str(p.status) ?? "checked";
      return { title: `CI ${status}`, detail: where, tone: status === "passed" ? "good" : status === "failed" ? "warn" : "info" };
    }
    case "controlled_recovery_measured": {
      const v = rec(p.verification ?? p);
      const n = v.consecutive_healthy;
      const of = v.required;
      const status = str(v.status);
      if (status === "verified") return { title: `Recovery verified: ${n} of ${of} healthy minutes`, detail: "Ready for an SRE to acknowledge", tone: "good" };
      if (typeof n === "number" && typeof of === "number" && (status === "holding" || status === null)) return { title: `Minute ${n} of ${of} healthy`, detail: where, tone: "info" };
      return { title: `Recovery ${status ?? "measured"}`, detail: where, tone: status === "unhealthy" || status === "cause-present" ? "warn" : "info" };
    }
    case "controlled_pr_opened":
      return { title: `Pull request ${str(p.pr_id) ?? ""} opened`.replace("  ", " "), detail: "Waiting for a platform engineer to approve the merge", tone: "info" };
    case "controlled_recovery_held":
      return { title: "Recovery held", detail: str(p.hold_reason), tone: "warn" };
    case "controlled_revision_observed":
      return { title: "Revision applied", detail: p.cause_removed === true ? "Cause removed" : where, tone: "good" };
    case "measurement_completed":
      return { title: eventLabel(e.type), detail: [str(p.query), str(p.status)].filter(Boolean).join(" · ") || null, tone: "info" };
    case "reasoning_succeeded":
    case "reasoning_finished":
      if (phase === "NEEDS_REVIEW") return { title: "Human evidence requested", detail: str(rec(p.result).missing_evidence) ?? where, tone: "warn" };
      if (phase === "AWAITING_REVIEW") return { title: "Finding ready for review", detail: where, tone: "good" };
      if (phase === "PROPOSED") return { title: "Proposal ready", detail: where, tone: "good" };
      return { title: eventLabel(e.type), detail: where, tone: "info" };
    case "reasoning_failed":
      return { title: "Reasoning failed", detail: str(p.error_code) ?? where, tone: "warn" };
    case "incident_closed":
      return { title: "Incident closed", detail: `by ${e.actor}`, tone: "good" };
    default:
      return { title: eventLabel(e.type), detail: [e.actor, where].filter(Boolean).join(" · ") || null, tone: "info" };
  }
}
