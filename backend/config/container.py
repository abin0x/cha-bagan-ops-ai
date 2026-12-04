"""Composition root: the one place that knows which adapter serves which port."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Optional

from django.conf import settings

from adapters.clock.clocks import FixtureClock, SystemClock
from adapters.config.mechanisms_file import load_mechanisms
from adapters.config.ports_file import PortsConfig, load_ports
from adapters.config.slo_file import load_slo
from adapters.config.store import ConfigStore
from adapters.fixtures.catalog import FixtureCatalog
from adapters.fixtures.part1 import Part1Fixtures
from adapters.fixtures.part2 import Part2Fixtures
from adapters.reasoning.fault import FaultReasoning
from adapters.reasoning.rules import RulesReasoning
from adapters.persistence.event_store import MemoryAuditStore, PostgresAuditStore
from core.ports import AuditStore, ChangeEventSource, Clock, LogQuery, MetricsQuery, Reasoning, TraceQuery
from core.slo.policy import SloPolicy
from core.usecases.diagnose import Diagnosis, diagnose
from core.usecases.slo import SloEvaluation, evaluate_dataset, evaluate_services


# The three configuration files. Each keeps its last valid version, so a bad edit never
# takes the platform down: see adapters/config/store.py.
configuration = ConfigStore()
configuration.register("ports", lambda: settings.PORTS_CONFIG, load_ports, reload=False)
configuration.register("slo", lambda: settings.SLO_CONFIG, load_slo)
configuration.register("mechanisms", lambda: settings.MECHANISMS_CONFIG, load_mechanisms)


@dataclass(frozen=True)
class Container:
    ports: PortsConfig
    clock: Clock
    audit_store: AuditStore
    metrics: MetricsQuery
    changes: ChangeEventSource
    logs: LogQuery
    traces: TraceQuery
    reasoning: Reasoning

    def slo_policy(self) -> SloPolicy:
        """Read on every call, so an edited policy file applies to the next evaluation.
        A file that fails validation leaves the last valid policy in force."""
        return configuration.get("slo").policy

    def mechanisms(self):
        return configuration.get("mechanisms")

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

    def diagnose(self, dataset_id: str, policy: Optional[SloPolicy] = None) -> Diagnosis:
        dataset = self.metrics.describe(dataset_id)
        if isinstance(self.clock, FixtureClock):
            self.clock.set(dataset.decision_time)
        return diagnose(
            self.metrics, self.logs, self.traces, self.changes, self.clock, policy or self.slo_policy(),
            self.mechanisms(), dataset_id, self.ports.max_clock_skew,
        )

    def evaluate_service_slos(self, dataset_id: str):
        dataset = self.metrics.describe(dataset_id)
        if isinstance(self.clock, FixtureClock):
            self.clock.set(dataset.decision_time)
        return evaluate_services(
            self.metrics, self.clock, configuration.get("slo").source, dataset_id, self.ports.max_clock_skew
        )


def build(ports: PortsConfig) -> Container:
    clock = FixtureClock(ports.clock_at) if ports.clock == "fixture" else SystemClock()
    audit_store = MemoryAuditStore() if ports.audit_store == "memory" else PostgresAuditStore()
    root = Path(ports.fixtures_root)
    root = root if root.is_absolute() else settings.BASE_DIR / root
    metrics = FixtureCatalog([Part1Fixtures(root), Part2Fixtures(root)])
    faults = Path(ports.faults_file)
    reasoning = (
        FaultReasoning(faults if faults.is_absolute() else settings.BASE_DIR / faults)
        if ports.reasoning == "fault" else RulesReasoning()
    )
    return Container(
        ports=ports, clock=clock, audit_store=audit_store, metrics=metrics, changes=metrics, logs=metrics,
        traces=metrics, reasoning=reasoning,
    )


@lru_cache(maxsize=1)
def container() -> Container:
    """Raises ConfigUnavailable while the ports file has never been valid. The failure
    is not cached: once the file is fixed the next request builds the container."""
    return build(configuration.get("ports"))
