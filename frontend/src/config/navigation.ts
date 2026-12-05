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
    label: "Respond",
    items: [
      { href: "/overview", label: "Overview", icon: "grid", hint: "Health at a glance" },
      { href: "/incidents", label: "Incidents", icon: "alert", hint: "What needs a decision now" },
    ],
  },
  {
    label: "Investigate",
    items: [
      { href: "/diagnosis", label: "Investigation", icon: "layers", hint: "Detect → evidence → cause → safety chain → decision" },
      { href: "/observations", label: "Telemetry", icon: "search", hint: "Requests, metrics, logs, traces" },
      { href: "/revisions", label: "Changes", icon: "git", hint: "Config changes in Git" },
      { href: "/audit", label: "Audit", icon: "history", hint: "Every decision, by whom" },
    ],
  },
  {
    label: "Configure",
    items: [
      { href: "/services", label: "Services", icon: "server", hint: "Service map" },
      { href: "/slo", label: "SLO", icon: "gauge", hint: "Objective and error budget" },
      { href: "/agent", label: "Agent", icon: "bot", hint: "Autonomy and guardrails" },
    ],
  },
  {
    label: "System",
    items: [
      { href: "/replays", label: "Replays", icon: "replay", hint: "Recorded runs" },
      { href: "/platform-health", label: "Health", icon: "pulse", hint: "API instances and readiness" },
    ],
  },
];

export const NAV_ITEMS = NAV_GROUPS.flatMap((g) => g.items.map((i) => ({ ...i, group: g.label })));

export const isActive = (pathname: string, href: string) => pathname === href || pathname.startsWith(`${href}/`);
