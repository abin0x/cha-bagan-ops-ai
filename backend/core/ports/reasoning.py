from __future__ import annotations

from typing import Protocol

from core.reasoning.contract import ReasoningOutput, ReasoningRequest


class Reasoning(Protocol):
    """Produces a proposal as raw text. The caller validates it; nothing here is trusted.

    An adapter that cannot answer returns `available=False` with a reason instead of raising,
    so the workflow can fall back and show a labelled degraded mode.
    """

    name: str

    def propose(self, request: ReasoningRequest) -> ReasoningOutput:
        ...
