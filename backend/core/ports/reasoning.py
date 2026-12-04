from __future__ import annotations

from typing import Protocol, TypeVar

from core.domain.actions import ReasoningOutput

RequestT = TypeVar("RequestT", contravariant=True)


class Reasoning(Protocol[RequestT]):
    """Produces a proposal as raw text. The caller validates it; nothing here is trusted.

    An adapter that cannot answer returns `available=False` with a reason instead of raising,
    so the workflow can fall back and show a labelled degraded mode.
    """

    name: str

    def propose(self, request: RequestT) -> ReasoningOutput:
        ...
