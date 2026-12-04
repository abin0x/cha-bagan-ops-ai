import type { ReplayRecord } from "@/features/replays/model";
import type { HealthCheck, PlatformHealthProjection } from "./model";

const observedAt = "2026-12-03T08:42:56Z";
const previousSuccess = "2026-12-03T08:39:37Z";

function record(id: string, type: string, service: string, query: string, result: string, when = observedAt): ReplayRecord {
  return {
    id,
    type,
    service,
    reporter: "Team-generated commander health snapshot",
    query,
    from: when,
    until: observedAt,
    result,
    gaps: "The evidence covers the recorded fixture window.",
  };
}

const populatedChecks = [
  ["fastapi", "FastAPI readiness", "Commander", "Ready", "Both configured API replicas reported ready and the database probe succeeded.", "readiness: api_replicas_ready = 2; database_ready = true"],
  ["worker", "Action worker", "Commander", "Healthy", "Heartbeat current. Two deliveries are queued and the oldest is 14 seconds old.", "worker: heartbeat_age_seconds = 4; queue_depth = 2; oldest_seconds = 14"],
  ["collector", "OpenTelemetry Collector", "Signal backends", "Healthy", "Receivers and exporters reported healthy. Latest signal reached the commander 8 seconds ago.", "collector: receivers_healthy = true; exporters_healthy = true; telemetry_age_seconds = 8"],
  ["prometheus", "Metrics · Prometheus", "Signal backends", "Healthy", "Payment counters and burn-window queries are available.", "metrics: prometheus_query_ready = true"],
  ["loki", "Logs · Loki", "Signal backends", "Healthy", "Scoped payment and controller log queries are available.", "logs: loki_query_ready = true"],
  ["tempo", "Traces · Tempo", "Signal backends", "Healthy", "Trace lookup is ready. Source coverage is constrained by configured sampling.", "traces: tempo_query_ready = true; sampled = true"],
  ["llm", "AI model gateway", "Commander", "Unavailable", "Model gateway timed out. Stored evidence and authorized manual review remain available.", "model: inference_probe_status = timeout; last_success = 2026-12-03T08:39:37Z"],
  ["controller", "Git and controller", "Adapters", "Healthy", "Fixture adapter reports the last successful synchronization.", "controller: adapter_mode = fixture; last_sync = 2026-12-03T08:37:00Z"],
] as const;

const checks: HealthCheck[] = populatedChecks.map(([id, dependency, group, status, detail, query]) => ({
  id,
  dependency,
  group,
  status,
  observedAt,
  lastSuccessAt: status === "Unavailable" ? previousSuccess : observedAt,
  detail,
  evidence: record(id, "Dependency check", dependency, query, detail, status === "Unavailable" ? previousSuccess : observedAt),
}));

export const platformHealthFixture: PlatformHealthProjection = {
  source: "team-generated",
  sequence: 38,
  observedAt,
  stale: false,
  commander: "Degraded",
  worker: "Running",
  queueDepth: 2,
  oldestQueuedSeconds: 14,
  telemetryAgeSeconds: 8,
  heartbeatAt: "2026-12-03T08:42:52Z",
  lastObservationAt: "2026-12-03T08:42:48Z",
  adapterMode: "Fixture",
  lastSyncAt: "2026-12-03T08:37:00Z",
  checks,
  alerts: [
    {
      id: "payment-burn",
      name: "Payment objective burn",
      rule: "1 h / 5 min at 14.4× · both windows covered",
      state: "Firing",
      firedAt: "2026-12-03T08:32:20Z",
      clearedAt: null,
      evidence: record("payment-burn", "Alert transition", "Payment authorization", "burn_long = 16.2; burn_short = 24.0; covered_long = 60/60; covered_short = 5/5", "Both covered windows exceeded 14.4×. Firing was observed at 14:32:20 BDT.", "2026-12-03T08:32:20Z"),
    },
    {
      id: "worker-queue-age",
      name: "Worker stall and queue age",
      rule: "Oldest message over 60 s or heartbeat absent over 30 s",
      state: "Cleared",
      firedAt: "2026-12-03T08:19:12Z",
      clearedAt: "2026-12-03T08:21:42Z",
      evidence: record("worker-queue-age", "Alert transition", "Action worker", "max_queue_age_seconds = 83; oldest_queue_seconds_at_clear = 18", "The oldest delivery age exceeded 60 seconds and subsequently returned below the alert threshold.", "2026-12-03T08:19:12Z"),
    },
    {
      id: "controller-reversion",
      name: "Controller reversion",
      rule: "An applied revision diverges from the intended revision",
      state: "Clear",
      firedAt: null,
      clearedAt: null,
      evidence: record("controller-reversion", "Alert evaluation", "Git and controller", "intended_revision == observed_revision", "No controller reversion was observed in the covered window."),
    },
  ],
};
