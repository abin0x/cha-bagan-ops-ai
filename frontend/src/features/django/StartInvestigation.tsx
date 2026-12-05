"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { newKey, sendCommand, type DjangoOutcome } from "@/lib/django/client";
import { Outcome } from "./Outcome";

/** POST /incidents for an on-call SRE: pick a dataset, the backend measures and queues the investigation. */
export function StartInvestigation({ datasets }: { datasets: string[] }) {
  const router = useRouter();
  const [dataset, setDataset] = useState(datasets[0] ?? "");
  const [reasoningMode, setReasoningMode] = useState("");
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<DjangoOutcome | null>(null);
  // One key per intent: a retry after a lost answer reuses it, a new choice gets a new one.
  const key = useRef<{ dataset: string; mode: string; key: string } | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!dataset) return;
    if (key.current?.dataset !== dataset || key.current.mode !== reasoningMode) {
      key.current = { dataset, mode: reasoningMode, key: newKey() };
    }
    setBusy(true);
    const intent = { dataset_id: dataset, ...(reasoningMode ? { reasoning_mode: reasoningMode } : {}) };
    const out = await sendCommand("/incidents", intent, key.current.key);
    setBusy(false);
    setOutcome(out);
    if (out.kind !== "unavailable") key.current = null;
    if (out.kind === "accepted") router.push(`/incidents/${out.data.id}`);
  };

  return (
    <form className="panel" onSubmit={submit} data-testid="dj-start">
      <div className="panel-body row" style={{ flexWrap: "wrap", gap: 10, alignItems: "end" }}>
        <div className="field" style={{ minWidth: 260 }}>
          <label htmlFor="dj-dataset" className="small">Dataset</label>
          <select id="dj-dataset" className="select" value={dataset} onChange={(e) => {
            setDataset(e.target.value);
            setReasoningMode("");
          }} data-testid="dj-dataset">
            {datasets.map((d) => (
              <option key={d} value={d}>{d}</option>
            ))}
          </select>
        </div>
        {dataset !== "agentic/scenario-R" ? (
          <div className="field">
            <label htmlFor="dj-reasoning" className="small">Investigation mode</label>
            <select id="dj-reasoning" className="select" value={reasoningMode} onChange={(e) => setReasoningMode(e.target.value)}>
              <option value="">Dataset default</option>
              <option value="hosted">Model-backed investigation</option>
              {dataset === "corrected/scenario-A" ? <option value="scripted">Scripted Case A</option> : null}
            </select>
          </div>
        ) : null}
        <button type="submit" className="btn btn-primary" disabled={busy || !dataset} data-testid="dj-start-submit">
          {busy ? "Starting…" : "Start investigation"}
        </button>
        {outcome ? <Outcome outcome={outcome} /> : null}
      </div>
    </form>
  );
}
