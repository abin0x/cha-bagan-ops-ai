/**
 * The Django incident contract (backend/entrypoints/api/handoff.py, adapters/persistence/handoff.py
 * and recovery.py). Field names are the backend's own; the console renders them as given.
 */

export type DjangoStatus =
  | "ATTRIBUTING"
  | "ATTRIBUTED"
  | "NEEDS_REVIEW"
  | "PLANNING"
  | "AWAITING_APPROVAL"
  | "EXECUTING"
  | "VERIFYING"
  | "RESOLVED"
  | "ESCALATED";

export interface DjangoImpact {
  failed: number;
  eligible: number;
  excluded: number;
  coverage: number;
  window_start: string;
  window_end: string;
  objective: number | string;
  basis?: string;
}

export interface DjangoIncidentSummary {
  merchant_readonly?: false;
  id: string;
  dataset_id: string;
  scope: string;
  cutoff: string;
  impact: DjangoImpact;
  investigation_mode: string;
  state: string;
  status: DjangoStatus | null;
  phase: string;
  priority: string | null;
  finding_revision: number;
}

export interface DjangoIncidentList {
  items: Array<DjangoIncidentSummary | DjangoMerchantIncident>;
  total: number;
}

export interface DjangoMerchantIncident {
  id: string;
  scope: string;
  cutoff: string;
  state: string;
  merchant_readonly: true;
  investigation_scope: { kind: "merchant"; service: string; merchant: string };
  impact: Pick<DjangoImpact, "failed" | "eligible" | "coverage" | "window_start" | "window_end">;
}

export interface DjangoMerchantDetail extends DjangoMerchantIncident {
  merchant_impact: Array<DjangoMerchantIncident["impact"] & {
    merchant: string;
    policy: { objective: number | string };
    policy_status: string;
  }>;
  evidence: Array<{ id: string; name: string; at: string | null; value: number; outcome: string | null }>;
}

export interface DjangoEvidence {
  id: string;
  kind: "impact" | "change" | "metric" | "log" | "span" | string;
  [k: string]: unknown;
}

export interface DjangoFinding {
  status: "finding" | "needs_evidence" | "no_incident" | string;
  summary: string;
  owner: string;
  evidence_ids: string[];
  change_ids: string[];
  alternative: string;
  missing_evidence: string;
  provider?: Record<string, unknown>;
}

export interface DjangoReview {
  actor: string;
  role: string;
  decision: "confirm" | "correct" | "decline" | string;
  rationale: string;
  finding_revision: number;
  evidence_digest: string;
  reviewed_at: string;
}

export interface DjangoPatch {
  change_id: string;
  target: string;
  field: string;
  from_value: string;
  to_value: string;
  base_revision: string;
  repository: string;
  path: string;
  object_kind: string;
}

export interface DjangoProposal {
  summary: string;
  target: string;
  expected_signal: string;
  verification: string;
  rollback: string;
  evidence_ids: string[];
  change_ids: string[];
  finding_revision: number;
  patch?: DjangoPatch[];
  [k: string]: unknown;
}

export interface DjangoPr {
  pr_id: string;
  repository: string;
  target: string;
  plan_revision: number;
  base_sha: string;
  head_sha: string;
  diff_digest: string;
  diff: string;
  mode?: string;
}

export interface DjangoDecision {
  actor: string;
  occurred_at: string;
  rationale: string;
  verification_digest: string;
}

export interface DjangoVerification {
  status: string;
  required: number;
  consecutive_healthy: number;
  samples: Array<Record<string, unknown>>;
  proof: Array<Record<string, unknown>>;
  budget: Record<string, unknown> | null;
  digest: string | null;
}

export interface DjangoRecovery {
  release?: { actor: string; occurred_at: string } | null;
  pr?: DjangoPr | null;
  grant?: { actor: string; issued_at: string; expires_at: string; status: string; rationale?: string } | null;
  ci?: { status: string; checks?: Record<string, boolean> } | null;
  merge?: { revision: string; merged_at?: string } | null;
  applied?: { revision: string; observed_at: string; cause_removed: boolean } | null;
  verification?: DjangoVerification | null;
  acknowledgment?: DjangoDecision | null;
  closure?: DjangoDecision | null;
  hold_reason?: string | null;
  status: string;
  plan_revision: number;
  plan_digest: string;
  effect_id: string;
}

export interface DjangoHistoryEvent {
  version: number;
  type: string;
  actor: string;
  occurred_at: string;
  payload: { role?: string; lifecycle?: { status: DjangoStatus | null; phase: string }; [k: string]: unknown };
}

export interface DjangoOperatorCaps {
  actor: string;
  roles: string[];
  can_review: boolean;
  can_release: boolean;
  can_approve_merge: boolean;
  can_close: boolean;
  can_takeover: boolean;
}

/** One guard's answer in the safety chain (backend/adapters/persistence/safety_gate.py). */
export interface DjangoHold {
  guard: string;
  outcome: string;
  reason: string;
  evidence: string[];
  cleared_by: string | null;
  details: Record<string, unknown>;
  /** On a clearable hold: the roles that may name it at release. */
  roles?: string[];
}

/**
 * The chain evaluated for this page, sent only while a release is possible. `clearable` are the
 * holds the releasing person must name in `acknowledged_holds`; the command evaluates the chain again.
 */
export interface DjangoReleaseSafety {
  error?: string;
  message?: string;
  clearable?: DjangoHold[];
  deciding_guard?: string | null;
  outcome?: string;
  status?: string;
  reason?: string;
  guards?: DjangoHold[];
  rollback_target?: DjangoHold | null;
}

export interface DjangoIncidentDetail extends DjangoIncidentSummary {
  release_safety?: DjangoReleaseSafety | null;
  evidence_digest: string;
  evidence: DjangoEvidence[];
  gaps: unknown[];
  finding: DjangoFinding | null;
  review: DjangoReview | null;
  proposal: DjangoProposal | null;
  proposal_digest: string | null;
  controlled_recovery_enabled: boolean;
  recovery: DjangoRecovery | null;
  history: DjangoHistoryEvent[];
  operator: DjangoOperatorCaps;
  receipt?: { key: string; event_seq: number; replayed: boolean };
}

export interface DjangoKillSwitch {
  active: boolean;
  version: number;
}

/** Who is signed in, as far as the backend tells us (it has no who-am-I endpoint). */
export type DjangoOperator =
  | { signedIn: false }
  | { signedIn: true; actor: string | null; roles: string[]; rolesKnown: boolean; noAccess: boolean };
