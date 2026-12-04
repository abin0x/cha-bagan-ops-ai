import { getFixtureIncident } from "@/lib/fixtures";
import type { ReplayEvent, ReplayRun } from "./model";

const cases = [
  ["A", "Availability burn", "Inspect the five-minute failure surge and objective preview."],
  ["B", "Canary cohort split", "Trace the raw failure rate to stable and canary payment cohorts."],
  ["C", "Edge load shedding", "Inspect the excluded edge cohort and the adjusted customer measure."],
  ["D", "Retry amplification", "Compare logical payment failures, failed attempts and fleet load."],
  ["E", "Replica-local fault", "Locate the affected replica and verify the incident severity."],
  ["F", "Recent human change", "Review the 22-minute change and the exact approval requirement."],
  ["G", "Controller conflict", "Inspect the refused direct write, escalation and human resume."],
  ["H", "Terminal escalation", "Inspect the stopped execution and its durable escalation."],
  ["I", "Competing causes", "Compare the two ranked findings and the next distinguishing observation."],
  ["J", "Older binding change", "Follow the binding evidence past a more recent unrelated change."],
  ["K", "Feature-flag change", "Open the feature-flag audit evidence at its source."],
  ["L", "Database dependency", "Inspect the database evidence behind the payment symptoms."],
  ["M", "Persistent retries", "A synchronized repair leaves retries elevated and closure held."],
  ["N", "Latency by route", "Inspect the two affected routes alongside healthy availability."],
  ["O", "Alert consolidation", "Follow the original alert records across the scoped service directory."],
  ["P", "Missing evidence", "Review the question the current evidence cannot answer."],
  ["Q", "Untrusted source text", "Inspect the flagged records alongside independent evidence."],
  ["R", "Bounded stop", "Inspect the failing guard, stop reason and recorded effect count."],
] as const;

function loadFixtureRun(id: string, caseId: string, title: string, description: string, seed: number): ReplayRun {
  const incident = getFixtureIncident(caseId === "Verified recovery" ? "HEALTHY" : caseId);
  const syncedAt = incident?.verification.syncedAt;
  const appliedRevision = incident?.verification.appliedRevision;
  const applied = appliedRevision && syncedAt ? { revision: appliedRevision, syncedAt } : null;
  const verification = incident?.verification;
  const heldGuard = incident?.plan.guards.find((guard) => guard.status === "Held");
  const history: ReplayEvent[] = incident?.events.map((event) => ({
    id: event.id,
    timestamp: event.at,
    label: event.title,
    detail: `${event.actor} · ${event.rationale}`,
    evidenceId: event.evidenceIds[0],
  })) ?? [];
  const paymentSamples: ReplayEvent[] = verification?.samples.map((sample, index) => ({
    id: `sample-${index + 1}`,
    timestamp: sample.at,
    label: `Payment window ${index + 1} · ${sample.covered ? sample.healthy ? "Healthy" : "Unhealthy" : "Gap"}`,
    detail: sample.observed,
    evidenceId: sample.evidenceId ?? undefined,
  })) ?? [];

  return {
    id,
    caseId,
    title,
    description,
    profile: "team-generated",
    seed: String(seed),
    evaluationTime: incident?.clock ?? null,
    status: incident ? "completed" : "blocked",
    blocker: incident ? undefined : `The team snapshot for ${caseId} is unavailable in this checkout.`,
    incidentId: incident?.id,
    events: [...paymentSamples, ...history].sort((first, second) => Date.parse(first.timestamp) - Date.parse(second.timestamp)),
    evidence: incident?.evidence.map((record) => ({
      id: record.id,
      type: record.type,
      service: record.service,
      reporter: record.reporter,
      query: record.query,
      from: record.startAt,
      until: record.endAt,
      result: record.result,
      gaps: record.gaps,
      untrusted: record.untrusted,
      sourceUrl: record.sourceUrl,
    })) ?? [],
    observations: verification?.samples.map((sample) => ({
      timestamp: sample.at,
      minutesAfterSync: syncedAt ? (Date.parse(sample.at) - Date.parse(syncedAt)) / 60_000 : null,
      requestCount: sample.requestCount ?? null,
      failedCount: sample.failedCount ?? null,
      retryCount: sample.retryCount ?? null,
      errorPercent: sample.errorPercent,
      retryPercent: sample.retryPercent,
      latencyMs: sample.latencyMs,
      covered: sample.covered,
      healthy: sample.healthy,
      evidenceId: sample.evidenceId,
    })) ?? [],
    applied,
    recovery: verification && incident ? {
      paymentStatus: verification.symptom === "Healthy" ? "healthy"
        : verification.symptom === "Unhealthy" ? "unhealthy" : "unknown",
      requiredMinutes: verification.holdMinutes,
      sampleIntervalMinutes: verification.sampleIntervalMinutes,
      coveredHealthyMinutes: verification.consecutiveHealthy,
      closureEligible: verification.closureEligible,
      closureReason: verification.closureReason,
      lifecycle: incident.lifecycle,
      humanClosure: verification.closedBy && verification.closedAt ? { actor: verification.closedBy, at: verification.closedAt } : undefined,
      guard: incident.plan.state === "Held" && heldGuard
        ? `${incident.plan.operation} held by ${heldGuard.name}. ${heldGuard.reason}`
        : undefined,
    } : null,
  };
}

const fixtureSnapshots = [
  loadFixtureRun("healthy", "Verified recovery", "Healthy recovery", "A synchronized repair is followed by a covered healthy hold.", 19),
  ...cases.map(([caseId, title, description], index) => loadFixtureRun(caseId.toLowerCase(), caseId, title, description, index + 1)),
];

const blockedOfficial: ReplayRun[] = cases.map(([caseId, title, description]) => ({
  id: `official-${caseId.toLowerCase()}`,
  caseId,
  title,
  description,
  profile: "official corrected",
  seed: null,
  evaluationTime: null,
  status: "blocked",
  blocker: `The official corrected source fixture for case ${caseId} was not supplied to this checkout. The original case input and its clock metadata are required.`,
  events: [],
  evidence: [],
  observations: [],
  applied: null,
  recovery: null,
}));

export const replayFixtures: ReplayRun[] = [...fixtureSnapshots, ...blockedOfficial];
