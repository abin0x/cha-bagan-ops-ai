"""Composition root: the one place that knows which adapter serves which port."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Optional

from django.conf import settings

from adapters.clock.clocks import FixtureClock, SystemClock
from adapters.config.ports_file import PortsConfig, load_ports
from adapters.config.slo_file import load_policy, load_policy_source
from adapters.fixtures.part1 import Part1Fixtures
from adapters.persistence.event_store import MemoryAuditStore, PostgresAuditStore
from core.ports import AuditStore, ChangeEventSource, Clock, LogQuery, MetricsQuery, TraceQuery
from core.slo.policy import SloPolicy
from core.usecases.slo import SloEvaluation, evaluate_dataset, evaluate_services


@dataclass(frozen=True)
class Container:
    ports: PortsConfig
    clock: Clock
    audit_store: AuditStore
    metrics: MetricsQuery
    changes: ChangeEventSource
    logs: LogQuery
    traces: TraceQuery

    def slo_policy(self) -> SloPolicy:
        """Read on every call, so an edited policy file applies to the next evaluation."""
        return load_policy(settings.SLO_CONFIG)

    def evaluate_slo(
        self, dataset_id: str, policy: Optional[SloPolicy] = None, as_of: Optional[datetime] = None
    ) -> SloEvaluation:
        dataset = self.metrics.describe(dataset_id)
        if as_of is not None and not (dataset.window.start <= as_of <= dataset.decision_time):
            raise ValueError("as_of must lie inside the telemetry window")
        if isinstance(self.clock, FixtureClock):
            # A replay clock stands at the position of the telemetry being replayed.
            self.clock.set(as_of or dataset.decision_time)
        return evaluate_dataset(
            self.metrics, self.clock, policy or self.slo_policy(), dataset_id, self.ports.max_clock_skew, as_of
        )

    def evaluate_service_slos(self, dataset_id: str):
        dataset = self.metrics.describe(dataset_id)
        if isinstance(self.clock, FixtureClock):
            self.clock.set(dataset.decision_time)
        return evaluate_services(
            self.metrics, self.clock, load_policy_source(settings.SLO_CONFIG), dataset_id, self.ports.max_clock_skew
        )


def build(ports: PortsConfig) -> Container:
    clock = FixtureClock(ports.clock_at) if ports.clock == "fixture" else SystemClock()
    audit_store = MemoryAuditStore() if ports.audit_store == "memory" else PostgresAuditStore()
    root = Path(ports.fixtures_root)
    metrics = Part1Fixtures(root if root.is_absolute() else settings.BASE_DIR / root)
    return Container(ports=ports, clock=clock, audit_store=audit_store, metrics=metrics, changes=metrics, logs=metrics, traces=metrics
    )


@lru_cache(maxsize=1)
def container() -> Container:
    return build(load_ports(settings.PORTS_CONFIG))
