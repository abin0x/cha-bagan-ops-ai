"""The agent's trajectory, kept through the AuditStore port in its own append-only stream,
`agent:<incident id>`, beside the incident's own stream.

Events: `agent_run_started`, one `agent_step` per step as it happens, `agent_run_finished`.
Budgets are per incident, so a new run starts from the usage and the call fingerprints of
every earlier run in the stream.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Tuple

from core.agent import Outcome, TrajectoryStep, Usage
from core.domain.events import NewEvent
from core.ports import AuditStore, ConcurrencyError

ACTOR = "agent"
ATTEMPTS = 5


def stream_of(incident_id: str) -> str:
    return f"agent:{incident_id}"


def _plain(value: Any) -> Any:
    """What a JSON column can hold."""
    return json.loads(json.dumps(value, default=str, ensure_ascii=False))


class TrajectoryRecorder:
    def __init__(self, store: AuditStore, incident_id: str,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.store = store
        self.stream = stream_of(incident_id)
        self._now = now
        self.run = 0

    def _append(self, kind: str, payload: Mapping[str, Any]) -> None:
        event = NewEvent(kind, ACTOR, self._now(), _plain(payload))
        for _ in range(ATTEMPTS):
            try:
                self.store.append(self.stream, self.store.stream_version(self.stream), [event])
                return
            except ConcurrencyError:
                continue
        raise ConcurrencyError(self.stream, self.store.stream_version(self.stream))

    def prior(self) -> Tuple[Usage, Dict[str, int]]:
        """Usage and call fingerprints of every earlier run of this incident."""
        usage, counts, runs = Usage(), {}, 0
        for event in self.store.load(self.stream):
            if event.type == "agent_run_started":
                runs = max(runs, int(event.payload.get("run", 0)))
            elif event.type == "agent_step":
                mark = event.payload.get("fingerprint")
                if mark:
                    counts[mark] = counts.get(mark, 0) + 1
            elif event.type == "agent_run_finished":
                used = event.payload.get("usage") or {}
                usage = usage.plus(Usage(int(used.get("steps", 0)), int(used.get("tool_calls", 0)),
                                         int(used.get("input_tokens", 0)), int(used.get("output_tokens", 0)),
                                         float(used.get("seconds", 0.0))))
        self.run = runs + 1
        return usage, counts

    def started(self, **details: Any) -> None:
        self._append("agent_run_started", {"run": self.run, **details})

    def step(self, step: TrajectoryStep) -> None:
        self._append("agent_step", {"run": self.run, **step.to_dict()})

    def finished(self, outcome: Outcome, prior: Usage, **details: Any) -> None:
        self._append("agent_run_finished", {
            "run": self.run, "outcome": outcome.status, "reason": outcome.reason, "stopped_by": outcome.stopped_by,
            "tool": outcome.tool, "steps": len(outcome.steps), "usage": outcome.usage.to_dict(),
            "incident_usage": prior.plus(outcome.usage).to_dict(), **details,
        })


def load_trajectory(store: AuditStore, incident_id: str) -> Dict[str, Any]:
    """Every run of the incident's agent with its steps, in the order they were stored."""
    runs: Dict[int, Dict[str, Any]] = {}
    steps: List[Dict[str, Any]] = []
    for event in store.load(stream_of(incident_id)):
        payload = dict(event.payload)
        number = int(payload.get("run", 0))
        run = runs.setdefault(number, {"run": number, "steps": []})
        if event.type == "agent_run_started":
            run.update({key: value for key, value in payload.items() if key != "run"},
                       started_at=event.occurred_at.isoformat())
        elif event.type == "agent_step":
            entry = {**payload, "version": event.version, "recorded_at": event.occurred_at.isoformat()}
            run["steps"].append(entry)
            steps.append(entry)
        elif event.type == "agent_run_finished":
            run["finished"] = {key: value for key, value in payload.items() if key != "run"}
            run["finished"]["at"] = event.occurred_at.isoformat()
    return {
        "incident_id": str(incident_id), "stream": stream_of(incident_id),
        "runs": [runs[number] for number in sorted(runs)], "steps": steps,
    }
