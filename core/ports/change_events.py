from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence

from core.domain.telemetry import ChangeEvent, TimeWindow


class ChangeEventSource(Protocol):
    """Change history from Git, GitOps controllers, the Kubernetes audit log and feature flags."""

    def changes(self, dataset_id: str, window: TimeWindow) -> Sequence[ChangeEvent]:
        """Changes in the window, oldest first, from every source the adapter can reach."""
        ...

    def sources_searched(self, dataset_id: str) -> Sequence[str]:
        """Names of the sources consulted, so an attribution can list where it looked."""
        ...

    def environment(self, dataset_id: str) -> Mapping[str, Any]:
        """Declared facts about the platform: service directory, controllers, sync windows."""
        ...
