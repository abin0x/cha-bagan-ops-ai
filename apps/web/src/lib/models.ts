export type SourceMode = "official corrected" | "labelled legacy" | "team-generated" | "live";

export type Lifecycle =
  | "DETECTED"
  | "ATTRIBUTING"
  | "ATTRIBUTED"
  | "NEEDS_REVIEW"
  | "PLANNING"
  | "AWAITING_APPROVAL"
  | "EXECUTING"
  | "VERIFYING"
  | "RESOLVED"
  | "ESCALATED";

export type Tone = "neutral" | "green" | "amber" | "red";
export type Severity = "SEV-1" | "SEV-2" | "SEV-3" | "Unrated";
export type Attribution = "Unattributed" | "AI proposed" | "Operator confirmed" | "Operator corrected";

export interface SourceContext {
  mode: SourceMode;
  profile: string;
  description: string;
}

export interface IncidentSummary {
  id: string;
  caseId: string;
  title: string;
  journey: string;
  scope: string;
  owner: string;
  severity: Severity;
  lifecycle: Lifecycle;
  attribution: Attribution;
  observedAt: string;
  failed: number | null;
  total: number | null;
  nextDecision: string;
  held: boolean;
  source: SourceContext;
}

export interface QueueProjection {
  incidents: IncidentSummary[];
  source: SourceContext;
  observedAt: string;
}

export interface Measurement {
  label: string;
  failed: number;
  total: number;
  note: string;
}

export interface Exclusion {
  label: string;
  count: number;
  failures: number;
  reason: string;
}

export interface BurnWindow {
  label: string;
  minutes: number;
  failures: number | null;
  total: number | null;
  observed: number | null;
  covered: number;
  expected: number;
}

export interface BurnTier {
  long: BurnWindow;
  short: BurnWindow;
  threshold: number;
  disposition: "Firing" | "Clear" | "Low traffic" | "Insufficient history";
}

export interface TrendSample {
  at: string;
  errorPercent: number | null;
  retryPercent: number | null;
  latencyMs: number | null;
}

export interface TrendMarker {
  at: string | null;
  kind: "Commit" | "Merge" | "Sync" | "Onset";
  label: string;
}

export interface ImpactProjection {
  startAt: string;
  endAt: string;
  journey: string;
  policyVersion: string;
  objective: number;
  raw: Measurement;
  eligible: Measurement;
  canary: Measurement | null;
  shed: Measurement | null;
  logical: Measurement | null;
  attempts: Measurement | null;
  fleetLoad: number | null;
  exclusions: Exclusion[];
  merchants: string[];
  routes: string[];
  note: string;
  distinctUsers: number | null;
  identityCoverage: string;
  budget: { remaining: number | null; consumed: number | null; history: string };
  burn: BurnTier[];
  samples: TrendSample[];
  markers: TrendMarker[];
}

export interface EvidenceRecord {
  id: string;
  title: string;
  type: string;
  service: string;
  reporter: string;
  query: string;
  startAt: string | null;
  endAt: string | null;
  recordedAt: string;
  result: string;
  gaps: string;
  untrusted?: boolean;
  sourceUrl?: string;
}

export interface FieldDelta {
  path: string;
  before: string | null;
  after: string | null;
}

export interface FindingCandidate {
  title: string;
  kind: "Configuration" | "Workload" | "Dependency" | "Evidence gap";
  confidence: string;
  forEvidence: string[];
  againstEvidence: string[];
  explanation: string;
}

export interface FindingsProjection {
  leading: FindingCandidate;
  alternative: FindingCandidate;
  question: string;
  decision: { kind: "Confirmed" | "Corrected"; causeKind?: FindingCandidate["kind"]; actor: string; at: string; rationale: string; title: string } | null;
  configuration: {
    object: string;
    fields: FieldDelta[];
    actor: string | null;
    appliedRevision: string | null;
    sourceEvidenceId: string;
    markers: TrendMarker[];
  } | null;
}

export type CommandAction =
  | "confirm-attribution"
  | "correct-attribution"
  | "edit-plan"
  | "approve-revision"
  | "reject-plan"
  | "resume-planning"
  | "close-incident"
  | "open-revert"
  | "merge-revert"
  | "lower-autonomy"
  | "stop-writes";

export interface Capability {
  action: CommandAction;
  label: string;
  allowed: boolean;
  reason: string;
}

export interface Permissions {
  actor: string;
  role: string;
  scope: string;
  capabilities: Capability[];
}

export interface Guard {
  name: "Human recency" | "Emergency" | "Self-heal ownership" | "Sync window" | "Idempotency" | "Blast radius" | "Autonomy" | "Approval";
  status: "Pass" | "Held" | "Unknown";
  reason: string;
  unblock: string;
}

export interface PlanStep {
  title: string;
  status: "Pending" | "Passed" | "Held" | "Failed";
  detail: string;
  at: string | null;
}

export interface PlanProjection {
  id: string;
  revision: number;
  title: string;
  nextDecision: string;
  description: string;
  state: "Proposed" | "Held" | "Approved" | "Applied" | "Rejected";
  target: string;
  fields: FieldDelta[];
  arguments: Record<string, string>;
  digest: string;
  operation: string;
  idempotencyClass: string;
  reversibility: string;
  blastRadius: string;
  owner: string;
  expectedSignal: string;
  holdMinutes: number;
  autonomy: "L0" | "L1" | "L2" | "L3";
  guards: Guard[];
  approval: { state: "Required" | "Approved" | "Invalidated" | "Expired"; expiresAt: string | null; actor: string | null };
  steps: PlanStep[];
  mergedRevision: string | null;
  attemptedRevision: string | null;
  appliedRevision: string | null;
  syncedAt: string | null;
  effectId: string | null;
  effectCount: number;
}

export interface VerificationSample extends TrendSample {
  covered: boolean;
  healthy: boolean | null;
  observed: string;
  evidenceId: string | null;
  requestCount?: number;
  failedCount?: number;
  retryCount?: number;
}

export interface VerificationProjection {
  expectedRevision: string | null;
  appliedRevision: string | null;
  syncedAt: string | null;
  symptom: "Healthy" | "Unhealthy" | "Awaiting samples";
  holdMinutes: number;
  sampleIntervalMinutes: number;
  consecutiveHealthy: number;
  availableSamples: number;
  samples: VerificationSample[];
  gapReason: string;
  target: string;
  observed: string;
  closureEligible: boolean;
  closureReason: string;
  closedBy: string | null;
  closedAt: string | null;
  budgetConsumed: number | null;
  budgetBasis?: string;
}

export interface IncidentEvent {
  id: string;
  sequence: number;
  at: string;
  actor: string;
  title: string;
  rationale: string;
  kind: "Observation" | "Proposal" | "Decision" | "Refusal" | "Effect" | "Replay" | "Closure" | "Escalation";
  revision: number | null;
  guard: string | null;
  effectId: string | null;
  evidenceIds: string[];
}

export interface TrajectoryEntry {
  id: string;
  at: string;
  tool: string;
  inputDigest: string;
  arguments: string;
  result: string;
  evidenceIds: string[];
  decision: string;
  durationMs: number | null;
  tokens: number | null;
  stopReason: string | null;
}

export interface EvaluationMeasure {
  label: string;
  observed: string;
  samples: number;
  coverage: string;
  denominator: number | null;
}

export interface IncidentProjection extends IncidentSummary {
  sequence: number;
  environment: string;
  clock: string;
  permissions: Permissions;
  csrfToken: string;
  impact: ImpactProjection;
  findings: FindingsProjection;
  plan: PlanProjection;
  verification: VerificationProjection;
  evidence: EvidenceRecord[];
  events: IncidentEvent[];
  trajectory: TrajectoryEntry[];
  evaluation: EvaluationMeasure[];
  correctionReuse: string | null;
}

export interface CommandInput {
  action: CommandAction;
  expectedSequence: number;
  expectedPlanRevision: number;
  scope: string;
  arguments: Record<string, string>;
  rationale: string;
}

export interface CommandReceipt {
  id: string;
  state: "acknowledged" | "applied" | "refused";
  sequence: number;
  effectId: string | null;
  duplicate: boolean;
  message: string;
}
