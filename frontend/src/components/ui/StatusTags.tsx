import type { AttributionStatus, Autonomy, GuardResult, Lifecycle, Severity, SourceProfile } from "@/lib/api/types";
import { Icon } from "./Icon";

export function SeverityTag({ severity }: { severity: Severity | null }) {
  if (!severity) return <span className="tag tag-unknown" data-testid="severity">Severity unknown</span>;
  const cls = severity === "SEV-1" ? "tag-red tag-solid-red" : severity === "SEV-2" ? "tag-amber tag-solid-amber" : severity === "SEV-3" ? "tag-amber" : "tag-neutral";
  return (
    <span className={`tag ${cls}`} data-testid="severity">
      <span className="visually-hidden">Impact severity </span>
      {severity}
    </span>
  );
}

const LIFECYCLE_LABEL: Record<Lifecycle, string> = {
  DETECTED: "Detected",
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

export function LifecycleTag({ lifecycle }: { lifecycle: Lifecycle }) {
  const cls =
    lifecycle === "ESCALATED" ? "tag-red" : lifecycle === "NEEDS_REVIEW" || lifecycle === "AWAITING_APPROVAL" ? "tag-amber" : lifecycle === "RESOLVED" ? "tag-green" : "tag-neutral";
  return (
    <span className={`tag ${cls}`} data-testid="lifecycle">
      <span className="visually-hidden">Lifecycle </span>
      {LIFECYCLE_LABEL[lifecycle]}
    </span>
  );
}

const ATTR_LABEL: Record<AttributionStatus, string> = {
  UNATTRIBUTED: "Unattributed",
  PROPOSED: "Attribution proposed",
  CONFIRMED: "Attribution confirmed",
  CORRECTED: "Attribution corrected",
  NEEDS_REVIEW: "Attribution needs review",
};

export function AttributionTag({ attribution }: { attribution: AttributionStatus }) {
  const cls = attribution === "CONFIRMED" || attribution === "CORRECTED" ? "tag-green" : attribution === "UNATTRIBUTED" ? "tag-unknown" : "tag-amber";
  return (
    <span className={`tag ${cls}`} data-testid="attribution">
      {ATTR_LABEL[attribution]}
    </span>
  );
}

const AUTONOMY_LABEL: Record<Autonomy, string> = {
  L0: "L0 · observe only",
  L1: "L1 · propose",
  L2: "L2 · approve exact action",
  L3: "L3 · guarded autonomous",
};

export function AutonomyTag({ level }: { level: Autonomy }) {
  return (
    <span className={`tag ${level === "L0" ? "tag-red" : "tag-neutral"}`} data-testid="autonomy">
      {level === "L0" ? <Icon name="stop" size={11} /> : null}
      {AUTONOMY_LABEL[level]}
    </span>
  );
}

const SOURCE_LABEL: Record<SourceProfile, string> = {
  "official-corrected": "Official corrected",
  legacy: "Legacy profile",
  "team-generated": "Team-generated",
  live: "Live",
};

export function SourceBadge({ profile }: { profile: SourceProfile }) {
  const cls = profile === "live" || profile === "official-corrected" ? "tag-green" : profile === "legacy" ? "tag-amber" : "tag-neutral";
  return (
    <span className={`tag ${cls}`} data-testid="source-profile" title="Data origin">
      <span className="visually-hidden">Data origin: </span>
      {SOURCE_LABEL[profile]}
    </span>
  );
}

export function GuardOutcome({ outcome }: { outcome: GuardResult["outcome"] }) {
  switch (outcome) {
    case "pass":
      return <span className="tag tag-green"><Icon name="check" size={11} />Pass</span>;
    case "hold":
      return <span className="tag tag-amber"><Icon name="pause" size={11} />Hold</span>;
    case "refuse":
      return <span className="tag tag-red"><Icon name="x" size={11} />Refused</span>;
    case "pending":
      return <span className="tag tag-amber"><Icon name="clock" size={11} />Pending</span>;
    default:
      return <span className="tag tag-unknown"><Icon name="minus" size={11} />Not evaluated</span>;
  }
}
