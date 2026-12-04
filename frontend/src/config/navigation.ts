import type { IconName } from "@/components/ui/Icon";

export interface NavItem {
  href: string;
  label: string;
  icon: IconName;
  /** Shown in the command palette under the label. */
  hint: string;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

/** Primary navigation. The sidebar, breadcrumbs and command palette all read this list. */
export const NAV_GROUPS: NavGroup[] = [
  {
    label: "Operate",
    items: [
      { href: "/overview", label: "Overview", icon: "grid", hint: "Reliability at a glance" },
      { href: "/incidents", label: "Incidents", icon: "alert", hint: "Queue of open incidents and decisions" },
    ],
  },
  {
    label: "Investigate",
    items: [
      { href: "/diagnosis", label: "Diagnosis", icon: "layers", hint: "Severity, attribution and retry amplification" },
      { href: "/observations", label: "Observations", icon: "search", hint: "Requests, metrics, logs and traces" },
      { href: "/revisions", label: "Revisions", icon: "git", hint: "Configuration changes in Git" },
      { href: "/audit", label: "Audit trail", icon: "history", hint: "Every decision, by entity" },
    ],
  },
  {
    label: "Configure",
    items: [
      { href: "/services", label: "Services", icon: "server", hint: "Service directory and edge path" },
      { href: "/slo", label: "SLO & error budget", icon: "gauge", hint: "Objective, burn-rate ladder, exclusions" },
      { href: "/agent", label: "Agent & guardrails", icon: "bot", hint: "Autonomy, guards and fault replay" },
    ],
  },
  {
    label: "System",
    items: [
      { href: "/replays", label: "Replays", icon: "replay", hint: "Recorded runs, compared side by side" },
      { href: "/platform-health", label: "Platform health", icon: "pulse", hint: "API instances, readiness, ports" },
    ],
  },
];

export const NAV_ITEMS = NAV_GROUPS.flatMap((g) => g.items.map((i) => ({ ...i, group: g.label })));

export const isActive = (pathname: string, href: string) => pathname === href || pathname.startsWith(`${href}/`);
