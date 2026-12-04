"""Reasoning adapter that replays recorded model outputs, good and bad, in order.

It exists to prove that the guardrails stop a misbehaving model. Only the recorded text
is read: the file's own labels for each output are not, so every verdict comes from the
guardrails and none from the file.
"""
from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
import re
from typing import List

from core.reasoning.contract import ReasoningOutput, ReasoningRequest

MAX_FIXTURE_BYTES = 262_144
MAX_VECTORS = 12
MAX_RAW_CHARS = 32_768
VECTOR_ID = re.compile(r"[A-Za-z0-9._-]{1,80}")


class FaultReasoning:
    name = "fault"

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._outputs: List[str] = []
        self._ids: List[str] = []
        self._failure = ""
        self._position = 0
        self.digest = ""
        try:
            with self._path.open("rb") as source:
                content = source.read(MAX_FIXTURE_BYTES + 1)
            if len(content) > MAX_FIXTURE_BYTES:
                raise ValueError("fault source is too large")
            vectors = json.loads(content)["outputs"]
            if not isinstance(vectors, list) or not 1 <= len(vectors) <= MAX_VECTORS:
                raise ValueError("fault source has an invalid number of responses")
            recorded = {}
            for index, vector in enumerate(vectors, 1):
                key = vector.get("id", str(index))
                raw = vector["raw"]
                if not isinstance(key, str) or not VECTOR_ID.fullmatch(key) or key in recorded:
                    raise ValueError("fault response has an invalid or duplicate ID")
                if not isinstance(raw, str) or not 1 <= len(raw) <= MAX_RAW_CHARS:
                    raise ValueError("fault response is missing or too large")
                raw.encode("utf-8")
                recorded[key] = raw
            self.digest = sha256(content).hexdigest()
            self._ids, self._outputs = list(recorded), list(recorded.values())
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            self._failure = f"cannot read fault outputs: {type(exc).__name__}"

    def __len__(self) -> int:
        return len(self._outputs)

    def last_id(self) -> str:
        """Id of the output most recently replayed, for the trajectory."""
        return self._ids[(self._position - 1) % len(self._ids)] if self._ids and self._position else ""

    def reset(self) -> None:
        self._position = 0

    def snapshot(self) -> tuple[dict[str, str], ...]:
        return tuple({"id": key, "raw": raw} for key, raw in zip(self._ids, self._outputs))

    def step(self, position: int) -> tuple[str, ReasoningOutput]:
        """Return one immutable vector for an incident-owned cursor."""
        if self._failure:
            return "", ReasoningOutput(self.name, False, "", failure="fault_source_unavailable")
        if not 0 <= position < len(self._outputs):
            return "", ReasoningOutput(self.name, False, "", failure="fault_source_exhausted")
        return self._ids[position], ReasoningOutput(self.name, True, self._outputs[position])

    def propose(self, request: ReasoningRequest) -> ReasoningOutput:
        if self._failure:
            return ReasoningOutput(self.name, False, "", failure=self._failure)
        raw = self._outputs[self._position % len(self._outputs)]
        self._position += 1
        return ReasoningOutput(self.name, True, raw)
