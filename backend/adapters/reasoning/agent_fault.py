"""Agent model that replays recorded model outputs, one per step, as `propose_plan` calls.

The model keeps its place across runs: a new run of the same incident continues with the
next recorded output, and after the last one it starts again from the first, as a faulty
model keeps answering. Only the recorded text is sent; the file's own labels for each
output are not read, so every verdict in the trajectory comes from the guardrails.
"""
from __future__ import annotations

from pathlib import Path
from typing import Mapping, Sequence

from adapters.reasoning.fault import FaultReasoning
from core.agent import Briefing, Exchange, ModelTurn, ToolCall


class FaultAgentModel:
    name = "fault"

    def __init__(self, outputs: Sequence[Mapping[str, str]], tool: str = "propose_plan") -> None:
        self._outputs = [(str(item["id"]), str(item["raw"])) for item in outputs]
        self._tool = tool
        self.sent = 0

    @classmethod
    def from_file(cls, path: Path, tool: str = "propose_plan") -> "FaultAgentModel":
        return cls(FaultReasoning(path).snapshot(), tool)

    @property
    def output_ids(self) -> tuple:
        return tuple(key for key, _ in self._outputs)

    @property
    def offered_all(self) -> bool:
        return self.sent >= len(self._outputs)

    def next_turn(self, briefing: Briefing, history: Sequence[Exchange]) -> ModelTurn:
        if not self._outputs:
            return ModelTurn(False, failure="fault_source_unavailable")
        key, raw = self._outputs[self.sent % len(self._outputs)]
        self.sent += 1
        return ModelTurn(True, (ToolCall(f"fault-{self.sent}", self._tool, raw),),
                         reasoning_summary=f"recorded output {key}", metadata={"model": "recorded-outputs"})
