import type { Metadata } from "next";
import { ReadFailure } from "@/components/StateMessage";
import { PageHeader } from "@/components/ui/Page";
import { AgentConsole } from "@/features/agent/AgentConsole";
import { getAgent } from "@/lib/api/server";

export const metadata: Metadata = { title: "Agent & guardrails" };

export default async function AgentPage() {
  const r = await getAgent();
  return (
    <div className="stack" data-testid="agent-page">
      <PageHeader
        title="Agent & guardrails"
        description="The bounded agent's configuration: reasoning adapter, autonomy per action, tool allowlist and budgets. Guardrails are enforced in code at five layers; the fault replay proves each one rejects what it should."
        endpoints={["GET /agent", "PUT /agent", "POST /agent/fault-replay"]}
      />
      <a href="/operator" className="btn">Open Investigator findings and recovery proposals</a>
      {r.ok ? <AgentConsole a={r.data} /> : <ReadFailure result={r} what="agent configuration" />}
    </div>
  );
}
