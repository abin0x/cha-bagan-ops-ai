import type { ReplayRecord, ViewMode } from "@/features/replays/model";

export type HealthStatus = "Ready" | "Healthy" | "Degraded" | "Unavailable" | "Unknown";

export interface HealthCheck {
  id: string;
  dependency: string;
  group: "Commander" | "Signal backends" | "Adapters";
  status: HealthStatus;
  observedAt: string | null;
  lastSuccessAt: string | null;
  detail: string;
  evidence: ReplayRecord | null;
}

export interface AlertTransition {
  id: string;
  name: string;
  rule: string;
  state: "Firing" | "Cleared" | "Clear" | "Unknown";
  firedAt: string | null;
  clearedAt: string | null;
  evidence: ReplayRecord | null;
}

export interface PlatformHealthProjection {
  source: string;
  sequence: number;
  observedAt: string;
  stale: boolean;
  commander: "Ready" | "Degraded" | "Unavailable" | "Unknown";
  worker: "Running" | "Stalled" | "Unavailable" | "Unknown";
  queueDepth: number | null;
  oldestQueuedSeconds: number | null;
  telemetryAgeSeconds: number | null;
  heartbeatAt: string | null;
  lastObservationAt: string | null;
  adapterMode: string;
  lastSyncAt: string | null;
  checks: HealthCheck[];
  alerts: AlertTransition[];
}

export type { ViewMode };
