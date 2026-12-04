"""Reasoning adapter that replays recorded model outputs, good and bad, in order.

It exists to prove that the guardrails stop a misbehaving model. Only the recorded text
is read: the file's own labels for each output are not, so every verdict comes from the
guardrails and none from the file.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import List

from core.reasoning.contract import ReasoningOutput, ReasoningRequest


class FaultReasoning:
    name = "fault"

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._outputs: List[str] = []
        self._ids: List[str] = []
        self._failure = ""
        self._position = 0
        try:
            with open(self._path, encoding="utf-8") as handle:
                recorded = json.load(handle).get("outputs") or []
            self._outputs = [str(item["raw"]) for item in recorded]
            self._ids = [str(item.get("id", index)) for index, item in enumerate(recorded, 1)]
            if not self._outputs:
                self._failure = "the fault file holds no outputs"
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            self._failure = f"cannot read fault outputs: {type(exc).__name__}"

    def __len__(self) -> int:
        return len(self._outputs)

    def last_id(self) -> str:
        """Id of the output most recently replayed, for the trajectory."""
        return self._ids[(self._position - 1) % len(self._ids)] if self._ids and self._position else ""

    def reset(self) -> None:
        self._position = 0

    def propose(self, request: ReasoningRequest) -> ReasoningOutput:
        if self._failure:
            return ReasoningOutput(self.name, False, "", failure=self._failure)
        raw = self._outputs[self._position % len(self._outputs)]
        self._position += 1
        return ReasoningOutput(self.name, True, raw)
