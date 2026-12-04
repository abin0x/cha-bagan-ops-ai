import type { Metadata } from "next";
import { ReadFailure } from "@/components/feedback/StateMessage";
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
        description="What the agent may do on its own, and the guards that stop it."
        endpoints={["GET /agent", "PUT /agent", "POST /agent/fault-replay"]}
      />
      <a href="/operator" className="btn">Open Investigator findings and recovery proposals</a>
      {r.ok ? <AgentConsole a={r.data} /> : <ReadFailure result={r} what="agent configuration" />}
    </div>
  );
}
