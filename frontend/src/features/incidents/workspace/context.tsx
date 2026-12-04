"use client";

import { createContext, useContext } from "react";
import type { Capability, CommandName, IncidentDetail } from "@/lib/api/types";

export interface WorkspaceCtx {
  incident: IncidentDetail;
  readOnly: boolean;
  /** Base path used for evidence reads: live incident or replay run. */
  evidenceBase: string;
  openEvidence: (id: string) => void;
  refresh: () => Promise<void>;
}

export const WorkspaceContext = createContext<WorkspaceCtx | null>(null);

export function useWorkspace(): WorkspaceCtx {
  const c = useContext(WorkspaceContext);
  if (!c) throw new Error("useWorkspace outside IncidentWorkspace");
  return c;
}

export function capabilityOf(incident: IncidentDetail, op: CommandName): Capability {
  return incident.capabilities.find((c) => c.operation === op) ?? { operation: op, allowed: false, reason: "The API did not grant this operation." };
}
