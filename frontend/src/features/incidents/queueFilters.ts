import type { IncidentSummary } from "@/lib/api/types";

export type StatusFilter = "open" | "held" | "review" | "all";
export const STATUS_FILTERS: { id: StatusFilter; label: string }[] = [
  { id: "open", label: "Open" },
  { id: "held", label: "Held" },
  { id: "review", label: "Needs review" },
  { id: "all", label: "All" },
];

export function parseStatus(v: string | string[] | undefined): StatusFilter {
  const s = Array.isArray(v) ? v[0] : v;
  return s === "held" || s === "review" || s === "all" ? s : "open";
}

export function matches(i: IncidentSummary, status: StatusFilter, q: string, service: string): boolean {
  if (status === "open" && i.lifecycle === "RESOLVED") return false;
  if (status === "held" && !i.held) return false;
  if (status === "review" && !(i.lifecycle === "NEEDS_REVIEW" || i.lifecycle === "AWAITING_APPROVAL" || i.attribution === "PROPOSED" || i.attribution === "NEEDS_REVIEW")) return false;
  if (service && i.scope.service !== service) return false;
  if (q) {
    const hay = `${i.id} ${i.title} ${i.journey} ${i.scope.service} ${i.scope.merchant ?? ""} ${(i.scope.routes ?? []).join(" ")} ${i.case_label ?? ""}`.toLowerCase();
    if (!hay.includes(q.toLowerCase())) return false;
  }
  return true;
}

const SEV_ORDER = { "SEV-1": 0, "SEV-2": 1, "SEV-3": 2, "SEV-4": 3 } as const;
export function sortIncidents(items: IncidentSummary[]): IncidentSummary[] {
  return [...items].sort((a, b) => {
    const ar = a.lifecycle === "RESOLVED" ? 1 : 0;
    const br = b.lifecycle === "RESOLVED" ? 1 : 0;
    if (ar !== br) return ar - br;
    const as = a.severity ? SEV_ORDER[a.severity] : 9;
    const bs = b.severity ? SEV_ORDER[b.severity] : 9;
    if (as !== bs) return as - bs;
    return Date.parse(b.last_observation_at) - Date.parse(a.last_observation_at);
  });
}
