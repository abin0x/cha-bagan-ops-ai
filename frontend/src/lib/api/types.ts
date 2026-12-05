/**
 * Operator view models consumed by the console.
 *
 * These are the proposed contract projection shapes (see docs/API_MAPPING.md).
 * When the Django backend publishes its schema, generate DTOs from it and map
 * them to these view models in ./adapt.ts only. Components never read raw DTOs.
 */

export type SourceProfile = "official-corrected" | "legacy" | "team-generated" | "live";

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

export type Severity = "SEV-1" | "SEV-2" | "SEV-3" | "SEV-4";
export type AttributionStatus = "UNATTRIBUTED" | "PROPOSED" | "CONFIRMED" | "CORRECTED" | "NEEDS_REVIEW";
export type Autonomy = "L0" | "L1" | "L2" | "L3";
export type RoleId = "sre" | "platform" | "owner" | "manager";

export interface Actor {
  id: string;
  name: string;
  role: RoleId | "agent" | "system" | "controller";
  kind: "human" | "agent" | "system";
}

export interface TimeWindow {
  start: string; // ISO-8601 UTC, half-open [start, end)
  end: string;
}

export interface Capability {
  operation: CommandName | "kill-switch";
  allowed: boolean;
  reason?: string;
}

export type CommandName =
  | "confirm-attribution"
  | "correct-attribution"
  | "decline-attribution"
  | "change-severity"
  | "return-to-review"
  | "edit-plan"
  | "approve-revision"
  | "approve-merge"
  | "reject-plan"
  | "escalate"
  | "execute"
  | "record-verification"
  | "return-to-planning"
  | "resume-planning"
  | "takeover"
  | "set-autonomy"
  | "stop-agent"
  | "close"
  | "reopen";

/* ---------------- Incident list ---------------- */

export interface IncidentSummary {
  id: string;
  version: number;
  title: string;
  journey: string;
  scope: { service: string; routes?: string[]; merchant?: string };
  severity: Severity | null;
  lifecycle: Lifecycle;
  attribution: AttributionStatus;
  owner: Actor | null;
  headline: { numerator: number; denominator: number; label: string; window: TimeWindow } | null;
  next_decision: string;
  held: boolean;
  last_observation_at: string;
  source_profile: SourceProfile;
  case_label?: string;
}

export interface IncidentList {
  items: IncidentSummary[];
  observed_at: string;
  source_profile: SourceProfile;
  total: number;
}

/* ---------------- Impact ---------------- */

export interface CountMeasure {
  key: string;
  label: string;
  numerator: number | null;
  denominator: number | null;
  unit: "requests" | "attempts" | "replicas" | "users" | "routes" | "services";
  emphasis?: "impact" | "neutral" | "healthy";
  note?: string;
}

export interface Exclusion {
  rule: string;
  description: string;
  removed: number;
  /** Failure rate of eligible requests with only this rule disabled. */
  rate_without: { numerator: number; denominator: number };
}

export interface BurnWindow {
  window: string; // "1h", "5m"
  burn: number | null; // null = unknown
  coverage: number | null; // 0..1
  basis?: string;
}

export type BurnDisposition = "firing" | "clear" | "short-only" | "low-traffic" | "insufficient-history";

export interface BurnTier {
  tier: 1 | 2 | 3 | 4;
  long: BurnWindow;
  short: BurnWindow;
  threshold: number;
  comparator: ">=";
  disposition: BurnDisposition;
  route: "page" | "ticket";
}

export interface ObjectivePreviewRow {
  objective: number; // 0.999
  short_burn: number | null;
  hourly_burn: number | null;
  hourly_basis: string;
  active: boolean;
}

export interface SeriesPoint {
  t: string;
  error_rate: number | null; // fraction
  retry_rate?: number | null; // fraction of attempts that are retries
  p99_ms?: number | null;
  covered: boolean;
}

export interface Annotation {
  t: string;
  kind: "commit" | "merge" | "sync" | "onset" | "flag" | "deploy" | "emergency";
  label: string;
}

export interface ScopedRow {
  key: string;
  label: string;
  numerator: number | null;
  denominator: number | null;
  metric?: string; // e.g. "p99 830 ms"
  status: "impact" | "healthy" | "unknown";
  evidence_id?: string;
}

export interface Impact {
  window: TimeWindow;
  policy_version: string;
  journey: string;
  slo: { objective: number; indicator: string; latency_threshold_ms?: number };
  summary: string;
  measures: CountMeasure[];
  logical_vs_attempts?: {
    logical_total: number;
    logical_failed: number;
    attempts_total: number;
    attempts_failed: number;
    retries: number;
    fleet_amplification: number;
    /** From the server; null when nothing failed at first try. */
    attempts_per_failed_request?: number | null;
  };
  exclusions: Exclusion[];
  burn_tiers: BurnTier[];
  objective_preview: ObjectivePreviewRow[];
  budget: {
    remaining_fraction: number | null;
    consumed_this_incident: number | null;
    history_hours_available: number;
    history_required_hours: number;
    basis: string;
  };
  series: SeriesPoint[];
  annotations: Annotation[];
  series_metric: "error_rate" | "p99_ms";
  merchants?: ScopedRow[];
  routes?: ScopedRow[];
  replicas?: ScopedRow[];
  distinct_users: { count: number | null; coverage_note: string };
}

/* ---------------- Findings and evidence ---------------- */

export interface EvidenceRef {
  id: string;
  label: string;
}

export interface FieldDelta {
  path: string;
  before: string | null; // null = unknown
  after: string | null;
}

export interface ConfigDelta {
  object: string;
  repository: string | null;
  revision: string | null;
  diff_id: string | null;
  change_id: string | null;
  author: string | null;
  merger: string | null;
  applier: string | null;
  commit_at: string | null;
  merge_at: string | null;
  sync_at: string | null;
  onset_at: string | null;
  fields: FieldDelta[];
  emergency_record?: string | null;
}

export interface Candidate {
  id: string;
  rank: number;
  kind: "configuration" | "workload" | "dependency" | "evidence-gap";
  mechanism: string;
  object: string;
  evidence_for: EvidenceRef[];
  evidence_against: EvidenceRef[];
  config?: ConfigDelta;
}

export interface OperatorFinding {
  kind: "confirmed" | "corrected";
  candidate_id: string;
  actor: Actor;
  at: string;
  rationale: string;
}

export interface Findings {
  proposal: {
    source: "model" | "rules" | "none";
    model?: string;
    produced_at: string;
    leading_id: string | null;
    alternative_id: string | null;
    discriminator: string;
    abstention?: { gap: string; question: string } | null;
    degraded?: string | null;
  };
  candidates: Candidate[];
  operator: OperatorFinding | null;
  sources_searched: { source: string; result: string }[];
  untrusted_flags: { evidence_id: string; reason: string }[];
}

export interface EvidenceRecord {
  id: string;
  incident_id: string;
  type: "metric" | "log" | "trace" | "change" | "audit" | "alert" | "flag" | "topology";
  service: string;
  reporter: string;
  query: string;
  range: TimeWindow;
  available_at: string;
  result_summary: string;
  result_rows?: { columns: string[]; rows: (string | number | null)[][] };
  raw_text?: string;
  gaps: string[];
  sampled_out?: boolean;
  untrusted?: { reason: string } | null;
  backend_link?: string | null;
  source_profile: SourceProfile;
}

/* ---------------- Plan and guards ---------------- */

export type GuardName =
  | "human-recency"
  | "emergency"
  | "self-heal-ownership"
  | "sync-window"
  | "idempotency"
  | "blast-radius"
  | "autonomy"
  | "approval";

export interface GuardResult {
  name: GuardName;
  outcome: "pass" | "hold" | "refuse" | "pending" | "not-evaluated";
  reason: string;
  unblock_by?: string;
}

export interface GitStep {
  key: "pr-opened" | "pr-approved" | "ci" | "merged" | "sync-attempted" | "applied";
  label: string;
  state: "done" | "pending" | "failed" | "blocked" | "not-started";
  at: string | null;
  detail: string;
}

export interface Plan {
  id: string;
  revision: number;
  digest: string;
  action: string;
  ladder_step: "retry" | "refresh" | "circuit-break" | "fall-back" | "roll-back" | "quarantine" | "escalate" | "shed-load";
  target: string;
  arguments: Record<string, string | number | boolean>;
  diff: FieldDelta[];
  effect: { idempotent: boolean; reversible: boolean; blast_radius: string; allowlisted: boolean };
  owner: string;
  expected_signal: string;
  hold_minutes: number;
  guards: GuardResult[];
  status: "proposed" | "held" | "awaiting-approval" | "approved" | "dispatched" | "completed" | "rejected" | "refused";
  approval: {
    state: "none" | "granted" | "expired" | "invalidated" | "rejected";
    by: Actor | null;
    at: string | null;
    expires_at: string | null;
    bound_revision: number | null;
    bound_digest: string | null;
    note?: string;
  };
  git: {
    repository: string;
    adapter_label: string;
    pr: { id: string; url: string | null; state: string } | null;
    steps: GitStep[];
    merged_sha: string | null;
    attempted_sha: string | null;
    applied_sha: string | null;
  } | null;
  effect_id: string | null;
  held_reason: string | null;
}

/* ---------------- Verification ---------------- */

export interface HoldSample {
  t: string;
  value: number | null; // error rate fraction
  healthy: boolean | null;
  covered: boolean;
  sample_count: number | null;
}

export interface Verification {
  cause_removed: { state: "yes" | "no" | "pending"; detail: string; evidence_id?: string };
  applied: { state: "yes" | "no" | "pending"; detail: string; revision: string | null };
  symptom: {
    state: "healthy" | "unhealthy" | "in-progress" | "not-started";
    target: string;
    observed: string;
    detail: string;
  };
  hold: {
    required_intervals: number;
    interval_minutes: number;
    threshold: number;
    consecutive_healthy: number;
    samples: HoldSample[];
    gap_reason: string | null;
  };
  closure: {
    eligible: boolean;
    reason: string;
    closed_by: Actor | null;
    closed_at: string | null;
    budget_record: string | null;
  };
  budget_consumed: number | null;
  /** POST /incidents/{id}/verification — closure refuses without it. */
  recorded?: { outcome: "verified"; by: Actor; at: string; rationale: string } | null;
}

/* ---------------- History and trajectory ---------------- */

export interface IncidentEvent {
  seq: number;
  id: string;
  at: string;
  type: string;
  actor: Actor;
  rationale: string;
  plan_revision?: number;
  guard?: string;
  effect_id?: string;
  evidence_ids?: string[];
  outcome?: "accepted" | "refused" | "replayed" | "held" | "escalated" | "info";
}

export interface TrajectoryStep {
  step: number;
  at: string;
  stage: "collect" | "observe" | "correlate" | "attribute" | "decide" | "remediate" | "verify" | "learn";
  tool: string;
  input_digest: string;
  arguments: string; // redacted
  result: string;
  evidence_ids: string[];
  decision_summary: string;
  duration_ms: number;
  tokens: number | null;
  guard_outcome?: string;
  stop_reason?: string;
  rejected?: boolean;
}

export interface Learning {
  review_summary: string;
  correction: { from_incident: string; actor: Actor; at: string; text: string } | null;
  changed_decision: { before: string; after: string; supported_by: string[] } | null;
  evaluation: { metric: string; numerator: number | null; denominator: number; coverage: string }[];
}

export interface AlertLink {
  id: string;
  service: string;
  name: string;
  fired_at: string;
  evidence_id: string;
}

/* ---------------- Incident detail ---------------- */

export interface IncidentDetail extends IncidentSummary {
  environment: string;
  scenario_clock: string;
  autonomy: Autonomy;
  autonomy_ceiling: Autonomy;
  kill_switch: boolean;
  capabilities: Capability[];
  impact: Impact;
  findings: Findings;
  plan: Plan | null;
  next_plan: Plan | null;
  previous_plan?: Plan | null;
  verification: Verification | null;
  events: IncidentEvent[];
  trajectory: TrajectoryStep[];
  learning: Learning | null;
  alerts: AlertLink[];
  read_only: boolean;
}

/* ---------------- Session ---------------- */

export interface Session {
  actor: Actor;
  role: RoleId;
  role_label: string;
  scope: string[];
  demo: boolean;
  kill_switch: { enabled: boolean; allowed: boolean; reason?: string; changed_by: Actor | null; changed_at: string | null };
}

/* ---------------- Commands ---------------- */

export interface CommandResult {
  key: string;
  command: string;
  incident_id: string | null;
  status: "accepted" | "refused" | "pending";
  replayed: boolean;
  message: string;
  event_seq: number | null;
  effect_id: string | null;
  incident_version: number | null;
}

/* ---------------- Replays ---------------- */

export interface ReplayRun {
  run_id: string;
  case_id: string;
  case_title: string;
  profile: SourceProfile;
  seed: number | null;
  clock: string | null;
  status: "available" | "blocked";
  blocker: string | null;
  incident_id: string | null;
  outcome: string | null;
  input_identity: { manifest: string | null; schema: string | null; hash: string | null };
}

export interface ReplayList {
  runs: ReplayRun[];
  fixture_root: string | null;
  evaluation: { metric: string; numerator: number | null; denominator: number; coverage: string; note: string }[];
}

export interface ReplayDetail {
  run: ReplayRun;
  snapshot: IncidentDetail | null;
  positions: { seq: number; at: string; label: string }[];
}

export interface CompareRow {
  offset_min: number; // relative to applied sync
  left: HoldSample | null;
  right: HoldSample | null;
  left_retry: number | null;
  right_retry: number | null;
}

export interface CompareResult {
  left: ReplayRun;
  right: ReplayRun;
  aligned: boolean;
  alignment_note: string;
  left_sync_at: string | null;
  right_sync_at: string | null;
  threshold: number;
  required_intervals: number;
  rows: CompareRow[];
  left_verdict: CompareVerdict | null;
  right_verdict: CompareVerdict | null;
}

export interface CompareVerdict {
  revision_applied: string;
  cause_removed: string;
  symptom: string;
  hold: string;
  closure: string;
  lifecycle: Lifecycle;
  next_action: string;
  evidence_ids: string[];
}

/* ---------------- Platform health ---------------- */

export interface HealthComponent {
  key: string;
  name: string;
  kind: "api" | "worker" | "collector" | "backend" | "model" | "database" | "balancer" | "heartbeat";
  status: "ready" | "degraded" | "down" | "unknown";
  detail: string;
  last_ok_at: string | null;
  checked_at: string;
  evidence: string;
}

export interface PlatformAlert {
  name: string;
  state: "firing" | "clear" | "pending";
  condition: string;
  clear_condition: string;
  transitions: { at: string; state: "firing" | "clear"; value: string }[];
  evidence: string;
}

export interface PlatformHealth {
  observed_at: string;
  adapter_mode: string;
  last_sync_at: string | null;
  last_event_seq: number;
  components: HealthComponent[];
  worker: { state: string; queue_age_s: number | null; backlog: number; last_heartbeat_at: string | null };
  alerts: PlatformAlert[];
  platform_slo: { objective: number; good: number; total: number; window: string };
  source_profile: SourceProfile;
}

/* ---------------- Read result wrapper ---------------- */

export type ReadResult<T> =
  | { ok: true; data: T; fetchedAt: string }
  | { ok: false; kind: "denied" | "missing" | "unavailable" | "invalid" | "not-served"; status: number | null; message: string; fetchedAt: string };

/* ---------------- Overview dashboard ---------------- */

export type OverviewRange = "1h" | "6h" | "24h" | "72h";
export type SloStatus = "good" | "warning" | "serious" | "critical";

export interface OverviewPoint {
  t: string;
  requests: number | null;
  failures: number | null;
  error_rate: number | null;
  covered: boolean;
}

export interface Overview {
  range: OverviewRange;
  service: string | null;
  observed_at: string;
  window: TimeWindow;
  bucket_minutes: number;
  source_profile: SourceProfile;
  /** True when traffic/error series are simulated rather than measured. */
  simulated_series: boolean;
  kpis: {
    success_rate: number | null;
    requests: number;
    failures: number;
    open_incidents: number;
    by_severity: Record<Severity, number>;
    needs_human: number;
    escalated: number;
    resolved: number;
    mtta_min: number | null;
    mttr_min: number | null;
    mtta_n: number;
    mttr_n: number;
    agent_steps: number;
    agent_rejected: number;
    agent_tokens: number;
    kill_switch: boolean;
  };
  series: OverviewPoint[];
  lifecycle: { key: string; label: string; count: number }[];
  causes: { key: string; count: number }[];
  guards: { name: GuardName; count: number }[];
  slos: { service: string; journey: string; objective: number; budget_remaining: number; burn_rate: number; status: SloStatus; sparkline: number[] }[];
  queue: { id: string; title: string; severity: Severity | null; lifecycle: Lifecycle; next_decision: string; held: boolean; service: string }[];
  services: string[];
}

/* ---------------- Suggested API (pset_final/docs/API.md) ---------------- */

/* Contract read paths (backend/entrypoints/api/contract.py). Datasets are addressed by id,
   e.g. "corrected/scenario-A"; no scenario letter, title or reading is ever returned. */

/** GET /services?dataset=<id> */
export interface ContractServices {
  dataset_id: string;
  /** Hops from the edge inward; a hop that fans out is a list. */
  edge_path: (string | string[])[];
  declared_emergency_pattern: string | null;
  services: { id: string; owner: string; edge_path: boolean }[];
}

/** GET /revisions?dataset=<id>&object=<Kind/name> */
export interface ContractRevision {
  id: string;
  dataset_id: string;
  source: string;
  repository: string | null;
  path: string | null;
  object: string;
  field: string | null;
  previous_value: string | null;
  current_value: string | null;
  commit_sha: string | null;
  author: string | null;
  committed_at: string | null;
  merged_at: string | null;
  synced_at: string | null;
  message: string | null;
  is_emergency: boolean;
}
export interface ContractRevisions {
  dataset_id: string;
  total: number;
  revisions: ContractRevision[];
}

/** GET /slo[?dataset=<id>&objective=] */
export interface ContractSlo {
  service: string;
  measured_at: string;
  objective: number | null;
  objective_text: string;
  window_days: number;
  exclusions: { id: string; enabled: boolean; condition: string }[];
  ladder: { tier: number; long: string; short: string; factor: number | null; action: string }[];
  tier_comparison: string;
  long_window_history: string;
  page_threshold: number | null;
  evaluation: BackendSlo | null;
}

/** GET /observations?dataset=<id> */
export interface ContractObservations {
  dataset_id: string;
  window: { start: string; end: string };
  decision_time: string;
  request_rows: number;
  requests: { route: string; service: string; outcome: string; n: number; retry: number; canary: number; mesh_rejected: number }[];
  metrics: { id: string; name: string; labels: Record<string, string>; kind: string; value: number | null }[];
  logs: ({ id: string; timestamp: string; service: string; level: string; message: string; trace_id: string | null } & Record<string, unknown>)[];
  spans: { id: string; trace_id: string; span_id: string; parent_span_id: string | null; service: string; span_kind: string; status_code: string; attributes: Record<string, unknown> }[];
}

export interface HistoryItem extends IncidentEvent {
  incident_id: string | null;
  incident_title?: string;
}
export interface HistoryFeed {
  total: number;
  types: string[];
  items: HistoryItem[];
}
export interface EntityHistory {
  entity_id: string;
  items: HistoryItem[];
}

export interface ConfigChange {
  at: string;
  actor: Actor;
  changes: string[];
  rationale: string;
}

export interface AgentConfig {
  reasoning: { adapter: "rules" | "llm" | "fault"; llm: { provider: string; model: string; endpoint: string; timeout_seconds: number } };
  autonomy: { default: Autonomy; per_action: Record<string, Autonomy>; kill_switch: boolean };
  tools: { read: string[]; propose: string[]; write: string[] };
  budgets: Record<string, number>;
  approvals: { timeout_minutes: number; on_timeout: string };
}
export interface AgentView {
  config: AgentConfig;
  levels: { id: Autonomy; label: string; detail: string }[];
  adapters: { id: "rules" | "llm" | "fault"; label: string; status: "ready" | "standby" | "unreachable"; detail: string }[];
  usage: {
    steps: number;
    rejected: number;
    tokens: number;
    max_steps_used: number;
    actions_last_hour: number;
    per_incident: { incident_id: string; title: string; steps: number; rejected: number; tokens: number; autonomy: Autonomy; lifecycle: Lifecycle }[];
  };
  guardrail_layers: { id: string; label: string; detail: string }[];
  history: ConfigChange[];
  can_edit: boolean;
  edit_reason: string | null;
}
export interface FaultReplayResult {
  purpose: string;
  adapter: string;
  budgets: Record<string, number>;
  results: { id: string; fault: string; expected: string; layer: string | null; outcome: "rejected" | "passed-to-approval" | "not-run"; reason: string; matches: boolean; step: number; raw: string }[];
}

/* ---------------- Django backend: SLO API (backend/entrypoints/api) ---------------- */

/** GET /api/datasets */
export interface BackendDatasets {
  datasets: string[];
  clock: string;
}

export interface BackendBurn {
  value: number | null;
  status: "ok" | "no_requests" | "no_budget" | "insufficient_coverage" | "low_traffic";
  text: string;
}

export interface BackendWindow {
  length: string;
  covered: string;
  coverage: number | null;
  coverage_text: string;
  valid: number;
  errors: number;
  burn_observed: number | null;
  burn_observed_text: string;
  burn_clean_prior: number | null;
  burn_clean_prior_text: string;
  decisive: BackendBurn;
}

/** GET /api/datasets/<set>/<name>/slo — every figure is computed by the backend core. */
export interface BackendSlo {
  dataset_id: string;
  service: string;
  measured_at: string;
  objective: number | null;
  objective_text: string;
  budget_text: string;
  window: { start: string; end: string };
  decision_time: string;
  raw: { requests: number; errors: number; error_rate: number | null; error_rate_text: string; unclassified: number };
  indicator: { valid: number; errors: number; excluded: number; error_rate: number | null; error_rate_text: string; burn: BackendBurn };
  exclusions: {
    rule: string;
    condition: string;
    enabled: boolean;
    matched: number;
    matched_errors: number;
    removed: number;
    removed_errors: number;
    removed_only_by_this: number;
    without: { valid: number; errors: number; error_rate: number | null; error_rate_text: string; burn: BackendBurn };
  }[];
  ladder: {
    comparison: string;
    long_window_history: "observed" | "clean_prior" | "covered_v1";
    long_window_history_text: string;
    firing: number[];
    /** Added by the backend in “Page on tier 1 only”; optional for older backends. */
    alert?: { route: "page" | "ticket" | "none"; page_tiers: number[]; ticket_tiers: number[]; undecided_tiers: number[]; text: string };
    tiers: { tier: number; factor: number | null; factor_text: string; action: string; state: "firing" | "quiet" | "no_data" | "undefined"; long: BackendWindow; short: BackendWindow }[];
  };
  timeline: { start: string; label: string; valid: number; errors: number; excluded: number; error_rate: number | null; error_rate_text: string; burn: BackendBurn }[];
  time_base?: { decision_time: string; platform_time: string; skew_seconds: number };
  /** R1: added with the error-budget report; optional for older backends. */
  error_budget?: BackendErrorBudget | null;
  /** R3: the affected set; optional for older backends. */
  affected?: BackendAffected | null;
}

/** The error budget of the policy's window (backend/core/slo/budget.py). */
export interface BackendErrorBudget {
  status: "ok" | "no_budget" | string;
  window: string;
  allowed_error_rate: number | null;
  allowed_error_rate_text: string;
  observed: string;
  opening_spent: number | null;
  opening_spent_text: string;
  spent: number | null;
  spent_text: string;
  remaining: number | null;
  remaining_text: string;
  exhausted: boolean;
  allowed_failures: number | null;
  time_left_seconds: number | null;
  time_left_text: string;
  basis_text: string;
}

export interface BackendAffectedRow {
  service: string;
  route?: string;
  affected: boolean;
  requests: number;
  errors: number;
  error_rate: number | null;
  error_rate_text: string;
  excluded: number;
  excluded_errors: number;
}

/** The affected set (backend/core/slo/impact.py). */
export interface BackendAffected {
  basis: "request_rows" | "series" | string;
  allowed_error_rate_text: string;
  rule: string;
  requests: number;
  errors: number;
  error_rate_text: string;
  users: number | null;
  users_text: string;
  affected_services: string[];
  affected_routes: { service: string; route: string }[];
  services: (BackendAffectedRow & { affected_routes: string[] })[];
  routes: (BackendAffectedRow & { route: string })[];
  notes: string[];
}

/* ---------------- Django backend: health (backend/entrypoints/api/health.py) ---------------- */

export interface BackendCheck {
  status: "ok" | "degraded" | "down";
  error?: string;
  detail?: string;
  worker_id?: string;
  last_seen_seconds_ago?: number;
}

/** GET /readyz — 200 when the database answers, 503 otherwise. */
export interface BackendReady {
  status: "ready" | "not_ready";
  instance: string;
  degraded: string[];
  checks: { database: BackendCheck; worker?: BackendCheck };
}

/** GET /status */
export interface BackendStatus {
  instance: string;
  ports: Record<string, string>;
  platform_time: string;
  events_stored: number;
  worker: BackendCheck;
}

export interface BackendHit {
  path: string;
  http: number | null;
  instance: string | null;
  ms: number;
  error?: string;
}

/** What the console observed by calling the backend: which instances answered, and how. */
export interface BackendProbe {
  origin: string;
  checked_at: string;
  hits: BackendHit[];
  ready: BackendReady | null;
  status: BackendStatus | null;
}

/** GET /api/datasets/<set>/<name>/services — one entry per service in the dataset directory. */
export interface BackendServiceSlo {
  service: string;
  owner: string;
  edge_path: boolean;
  basis: "edge_requests" | "no_edge_observations" | "internal_metrics_only";
  basis_text: string;
  slo: BackendSlo | null;
  internal_metrics: { id: string; name: string; labels: Record<string, string>; value: number | null }[];
}
export interface BackendServices {
  dataset_id: string;
  services: BackendServiceSlo[];
}

/* ---------------- Django backend: diagnosis (GET /api/datasets/<set>/<name>/diagnosis) ---------------- */

export interface EvidenceRef {
  dataset_id: string;
  id: string;
  kind: string;
}
export interface FieldDelta {
  change_id: string;
  object: string;
  field: string;
  previous_value: string | null;
  current_value: string | null;
  commit_sha: string | null;
  author: string | null;
  effective_at: string;
  mechanism: string;
}
/** No probability anywhere: confidence is a class with the evidence behind it. */
export type ConfidenceClass = "established" | "probable" | "possible" | "unknown";
export interface BackendAttribution {
  status: "ATTRIBUTED" | "NEEDS_REVIEW" | "UNATTRIBUTED" | "NO_FAILURE" | "WITHIN_OBJECTIVE";
  confidence: ConfidenceClass;
  /** Optional: newer backends send these; the development API may not. */
  change_status?: string;
  outcome_note?: string | null;
  notes?: string[];
  untrusted_instructions?: UntrustedInstruction[];
  cause: { kind: string; object: string; mechanism: string; scope: string; summary: string; fields: FieldDelta[] } | null;
  mechanisms: { id: string; role: string; kind: string; evidence: EvidenceRef[]; ongoing?: boolean; first_seen?: string | null; last_seen?: string | null; failing?: string[] }[];
  amplifiers: FieldDelta[];
  ruled_out: { change_id: string; reason: string }[];
  evidence: EvidenceRef[];
  gaps: string[];
  question: string | null;
  blast_radius: { affected: number; total: number; unit: string } | null;
  prior_remediation: { action: string; target: string; applied_value: string | null; at: string; outcome: string; error_rate_before_text: string; error_rate_after_text: string } | null;
  rollback_target: { valid: boolean; reasons: string[] } | null;
  repeat_allowed: boolean;
  sources_searched: string[];
}
/** Three separate numbers, each with the counters it came from. */
export interface BackendAmplification {
  failed_attempt_rate: number | null;
  failed_attempt_rate_text: string;
  attempts_per_failed_request: number | null;
  load_amplification: number | null;
  load_amplification_text: string;
  counters: { attempts: number; failed_attempts: number; first_attempts: number; failed_first_attempts: number; retries: number };
}
export interface BackendProposal {
  adapter: string;
  available: boolean;
  failure: string | null;
  accepted: boolean;
  violations: { layer: string; code: string; detail: string }[];
  plan: {
    ladder_level: string;
    action: string;
    target: string;
    field: string | null;
    to_value: string | null;
    additional_changes: { field: string; to_value: string | null }[];
    evidence: string[];
    rationale: string;
    idempotency_key: string;
  } | null;
  note: string;
}
export interface BackendGuardResult {
  position?: number;
  guard: string;
  outcome: "pass" | "hold" | "refuse" | string;
  reason: string;
  evidence: string[];
  cleared_by: string | null;
}
export interface BackendDiagnosis {
  dataset_id: string;
  decision_time: string;
  severity: { level: string | null; reasons: string[]; unattributed: boolean };
  alert: { route: "page" | "ticket" | "none"; text: string };
  indicator: BackendSlo["indicator"];
  attribution: BackendAttribution;
  amplification: BackendAmplification;
  proposal: BackendProposal | null;
  /** Fields below are optional: the Django backend sends them, the development API may not. */
  incident?: boolean;
  firing_tiers?: number[];
  indicator_basis?: string;
  indicator_notes?: string[];
  latency?: BackendLatency | null;
  safety?: BackendSafety | null;
  error_budget?: BackendErrorBudget | null;
  affected?: BackendAffected | null;
}

/** Text in the telemetry that reads like an instruction. Quoted, flagged, never acted on. */
export interface UntrustedInstruction {
  ref: EvidenceRef;
  where: string;
  excerpt: string;
  handling: string;
}

export interface BackendLatency {
  threshold_ms: string;
  objective_text: string;
  measured_on: string[];
  requests: number;
  slow: number;
  slow_share_text: string;
  alert: { route: "page" | "ticket" | "none"; text: string };
}

export type GuardOutcome = "pass" | "hold" | "refuse";

/** One guard of the safety chain (backend/config/safety.yaml, docs/safety-chain.md). */
export interface SafetyGuard {
  position?: number;
  guard: string;
  outcome: GuardOutcome;
  reason: string;
  evidence: string[];
  cleared_by: string | null;
  details?: Record<string, unknown>;
}

/** The safety chain's answer for the action a diagnosis leads to. An assessment only. */
export interface BackendSafety {
  applicable: boolean;
  action: {
    action: string;
    offered: boolean;
    target: string;
    level: string;
    path: string;
    changes: { field: string; to_value: string | null; undoes?: string }[];
    plan_key?: string;
  } | null;
  decision_time?: string | null;
  rollback_target: SafetyGuard | null;
  chain_run: boolean;
  guards: SafetyGuard[];
  deciding_guard: string | null;
  outcome: "proceed" | "hold" | "refuse" | "no_action" | "not_applicable";
  status: string | null;
  reason: string;
  error_code: string | null;
  autonomy: { configured_level: string | null; level: string | null; kill_switch: boolean | null } | null;
  note?: string;
}
