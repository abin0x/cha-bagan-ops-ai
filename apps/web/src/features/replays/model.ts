export type ViewMode = "live" | "fixture";

import type { SourceMode } from "@/lib/models";

export type ReplayProfile = SourceMode;

export interface ReplayObservation {
  timestamp: string;
  minutesAfterSync: number | null;
  requestCount: number | null;
  failedCount: number | null;
  retryCount: number | null;
  errorPercent: number | null;
  retryPercent: number | null;
  latencyMs: number | null;
  covered: boolean;
  healthy: boolean | null;
  evidenceId: string | null;
}

export interface ReplayEvent {
  id: string;
  timestamp: string;
  label: string;
  detail: string;
  evidenceId?: string;
}

export interface ReplayRecord {
  id: string;
  type: string;
  service: string;
  reporter: string;
  query: string;
  from: string | null;
  until: string | null;
  result: string;
  gaps: string;
  untrusted?: boolean;
  sourceUrl?: string;
}

export interface ReplayRun {
  id: string;
  caseId: string;
  title: string;
  description: string;
  profile: ReplayProfile;
  seed: string | null;
  evaluationTime: string | null;
  status: "completed" | "blocked";
  blocker?: string;
  incidentId?: string;
  events: ReplayEvent[];
  evidence: ReplayRecord[];
  observations: ReplayObservation[];
  applied: { revision: string; syncedAt: string } | null;
  recovery: {
    paymentStatus: "healthy" | "unhealthy" | "unknown";
    requiredMinutes: number;
    sampleIntervalMinutes: number;
    coveredHealthyMinutes: number;
    closureEligible: boolean;
    closureReason: string;
    lifecycle: string;
    humanClosure?: { actor: string; at: string };
    guard?: string;
  } | null;
}

const dhakaFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Dhaka",
  year: "numeric",
  month: "short",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

const dhakaClockFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Dhaka",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

export function dhakaTime(timestamp: string | null | undefined) {
  return timestamp && Number.isFinite(Date.parse(timestamp))
    ? `${dhakaFormatter.format(new Date(timestamp))} BDT`
    : "Unknown";
}

export function dhakaClock(timestamp: string) {
  return Number.isFinite(Date.parse(timestamp)) ? dhakaClockFormatter.format(new Date(timestamp)) : "Unknown";
}

export function scopedHref(path: string, mode: ViewMode, values: Record<string, string | undefined> = {}) {
  const query = new URLSearchParams();
  if (mode === "fixture") query.set("mode", mode);
  for (const [key, value] of Object.entries(values)) {
    if (value) query.set(key, value);
  }
  const search = query.toString();
  return search ? `${path}?${search}` : path;
}
