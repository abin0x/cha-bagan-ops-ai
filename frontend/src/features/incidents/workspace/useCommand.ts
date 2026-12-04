"use client";

import { useCallback, useRef, useState } from "react";
import { newIntentKey, reconcile, sendCommand, type CommandOutcome, type CommandRequest } from "@/lib/api/client";
import type { CommandName } from "@/lib/api/types";
import { useWorkspace } from "./context";

/**
 * One operator intent = one idempotency key. The key survives lost responses
 * and retries, and is discarded only once the server acknowledges or refuses
 * the intent, or the operator changes what they are submitting.
 */
export function useCommand(command: CommandName) {
  const { incident, refresh } = useWorkspace();
  const key = useRef<string | null>(null);
  const lastBody = useRef<string>("");
  const [pending, setPending] = useState(false);
  const [outcome, setOutcome] = useState<CommandOutcome | null>(null);

  const submit = useCallback(
    async (body: Record<string, unknown>) => {
      if (pending) return null; // no duplicate submission while one is in flight
      const serialized = JSON.stringify(body);
      if (!key.current || serialized !== lastBody.current) {
        key.current = newIntentKey();
        lastBody.current = serialized;
      }
      const req: CommandRequest = { incidentId: incident.id, command, body, key: key.current };
      setPending(true);
      setOutcome(null);
      let r = await sendCommand(req);
      // Server still processing the same key: poll its stored result briefly.
      for (let i = 0; i < 6 && r.kind === "pending"; i++) {
        await new Promise((res) => setTimeout(res, 500));
        r = await reconcile(req);
      }
      setPending(false);
      setOutcome(r);
      if (r.kind === "accepted" || r.kind === "refused" || r.kind === "denied" || r.kind === "invalid" || r.kind === "conflict") {
        key.current = null; // intent finished (either way)
      }
      if (r.kind !== "uncertain" && r.kind !== "outage") {
        await refresh(); // authoritative view, never optimistic
      }
      return r;
    },
    [command, incident.id, pending, refresh],
  );

  const reset = useCallback(() => {
    setOutcome(null);
  }, []);

  return { submit, pending, outcome, reset };
}
