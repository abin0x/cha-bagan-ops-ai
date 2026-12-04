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
from adapters.config.slo_file import load_policy, load_policy_source
from adapters.fixtures.catalog import FixtureCatalog
from adapters.fixtures.part1 import Part1Fixtures
from adapters.fixtures.part2 import Part2Fixtures
from adapters.persistence.event_store import MemoryAuditStore, PostgresAuditStore
from adapters.reasoning.fault import FaultReasoning
from adapters.reasoning.rules import RulesReasoning
from core.attribution.evidence import Bundle
from core.ports import AuditStore, ChangeEventSource, Clock, LogQuery, MetricsQuery, Reasoning, TraceQuery
from core.reasoning.contract import ReasoningRequest
from core.slo.policy import SloPolicy
from core.usecases.diagnose import Diagnosis, diagnosis_snapshot
from core.usecases.slo import SloEvaluation, evaluate_dataset, evaluate_services


@dataclass(frozen=True)
class Container:
    ports: PortsConfig
    clock: Clock
    audit_store: AuditStore
    compact_fixtures: Part1Fixtures
    metrics: MetricsQuery
    changes: ChangeEventSource
    logs: LogQuery
    traces: TraceQuery
    reasoning: Reasoning[ReasoningRequest]

    def slo_policy(self) -> SloPolicy:
        """Read on every call, so an edited policy file applies to the next evaluation."""
        return load_policy(settings.SLO_CONFIG)

    def decision_clock(self, at: datetime) -> Clock:
        """The cached container can serve overlapping replays at different cutoffs."""
        return FixtureClock(at) if isinstance(self.clock, FixtureClock) else self.clock

    def evaluate_slo(
        self, dataset_id: str, policy: Optional[SloPolicy] = None, as_of: Optional[datetime] = None
    ) -> SloEvaluation:
        dataset = self.metrics.describe(dataset_id)
        if as_of is not None and not (dataset.window.start <= as_of <= dataset.decision_time):
            raise ValueError("as_of must lie inside the telemetry window")
        return evaluate_dataset(
            self.metrics, self.decision_clock(as_of or dataset.decision_time), policy or self.slo_policy(),
            dataset_id, self.ports.max_clock_skew, as_of
        )

    def diagnose(
        self, dataset_id: str, policy: Optional[SloPolicy] = None, *, as_of: Optional[datetime] = None,
    ) -> Diagnosis:
        return self.diagnosis_snapshot(dataset_id, policy, as_of=as_of)[1]

    def diagnosis_snapshot(
        self, dataset_id: str, policy: Optional[SloPolicy] = None, *, as_of: Optional[datetime] = None,
    ) -> tuple[Bundle, Diagnosis]:
        dataset = self.metrics.describe(dataset_id)
        clock = self.decision_clock(as_of or dataset.decision_time)
        return diagnosis_snapshot(
            self.metrics, self.logs, self.traces, self.changes, clock, policy or self.slo_policy(),
            load_mechanisms(settings.MECHANISMS_CONFIG), dataset_id, self.ports.max_clock_skew, as_of=as_of,
        )

    def evaluate_service_slos(self, dataset_id: str):
        dataset = self.metrics.describe(dataset_id)
        return evaluate_services(
            self.metrics, self.decision_clock(dataset.decision_time), load_policy_source(settings.SLO_CONFIG),
            dataset_id, self.ports.max_clock_skew
        )


def build(ports: PortsConfig) -> Container:
    clock = FixtureClock(ports.clock_at) if ports.clock == "fixture" else SystemClock()
    audit_store = MemoryAuditStore() if ports.audit_store == "memory" else PostgresAuditStore()
    root = Path(ports.fixtures_root)
    root = root if root.is_absolute() else settings.BASE_DIR / root
    compact_fixtures = Part1Fixtures(root)
    metrics = FixtureCatalog([compact_fixtures, Part2Fixtures(root)])
    faults = Path(ports.faults_file)
    reasoning = (
        FaultReasoning(faults if faults.is_absolute() else settings.BASE_DIR / faults)
        if ports.reasoning == "fault" else RulesReasoning()
    )
    return Container(
        ports=ports, clock=clock, audit_store=audit_store, compact_fixtures=compact_fixtures, metrics=metrics,
        changes=metrics, logs=metrics, traces=metrics, reasoning=reasoning,
    )


@lru_cache(maxsize=1)
def container() -> Container:
    return build(load_ports(settings.PORTS_CONFIG))
