"""Composition root: the one place that knows which adapter serves which port."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Optional

from django.conf import settings

from adapters.clock.clocks import FixtureClock, SystemClock
from adapters.config.agent_file import load_agent
from adapters.config.mechanisms_file import load_mechanisms
from adapters.config.ports_file import PortsConfig, load_ports
from adapters.config.safety_file import load_safety
from adapters.config.slo_file import load_slo
from adapters.config.store import ConfigStore
from adapters.fixtures.catalog import FixtureCatalog
from adapters.fixtures.part1 import Part1Fixtures
from adapters.fixtures.part2 import Part2Fixtures
from adapters.live_telemetry import LiveTelemetry
from adapters.persistence.event_store import MemoryAuditStore, PostgresAuditStore
from adapters.platform_tracing import span
from adapters.reasoning.fault import FaultReasoning
from adapters.reasoning.rules import RulesReasoning
from core.agent.policy import AgentPolicy
from core.attribution.evidence import Bundle
from core.ports import AuditStore, ChangeEventSource, Clock, LogQuery, MetricsQuery, Reasoning, TraceQuery
from core.reasoning.contract import ReasoningRequest
from core.safety.facts import Runtime
from core.safety.policy import SafetyPolicy
from core.slo.policy import SloPolicy
from core.usecases.diagnose import Diagnosis, diagnosis_snapshot
from core.usecases.safety import Assessment, assess, assess_action
from core.usecases.slo import SloEvaluation, evaluate_dataset, evaluate_services


# The three configuration files. Each keeps its last valid version, so a bad edit never
# takes the platform down: see adapters/config/store.py.
configuration = ConfigStore()
configuration.register("ports", lambda: settings.PORTS_CONFIG, load_ports, reload=False)
configuration.register("slo", lambda: settings.SLO_CONFIG, load_slo)
configuration.register("mechanisms", lambda: settings.MECHANISMS_CONFIG, load_mechanisms)
configuration.register("safety", lambda: settings.SAFETY_CONFIG, load_safety)
configuration.register("agent", lambda: settings.AGENT_CONFIG, load_agent)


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
        """Read on every call, so an edited policy file applies to the next evaluation.
        A file that fails validation leaves the last valid policy in force."""
        return configuration.get("slo").policy

    def mechanisms(self):
        return configuration.get("mechanisms")

    def safety_policy(self) -> SafetyPolicy:
        return configuration.get("safety")

    def agent_policy(self) -> AgentPolicy:
        """The agent's budget and tool allowlist, read when a run starts."""
        return configuration.get("agent")

    def assess_safety(
        self, bundle: Bundle, result: Diagnosis, runtime: Optional[Runtime] = None, action: Optional[str] = None,
        values=None,
    ) -> Assessment:
        """The guards' answer for the action this diagnosis leads to, computed now: the
        policy file and the moment's facts are read on every call. `values`: what a named
        approver set on the plan, by field."""
        return assess(bundle, result, self.safety_policy(), self.mechanisms(), runtime or Runtime(), action, values)

    def assess_action(self, bundle: Bundle, result: Diagnosis, runtime: Runtime, *, action: str, target: str,
                      changes) -> Assessment:
        """The guards' answer for one action on one object, such as a circuit-break on a route."""
        return assess_action(bundle, result, self.safety_policy(), runtime, action=action, target=target,
                             changes=changes)

    def remediation(self):
        """The Remediation port. `simulated` changes no cluster: it keeps the state of each
        route it was asked to change, and says so wherever its result is shown."""
        name = self.ports.remediation_adapter
        if name == "simulated":
            from adapters.remediation.simulated import DatabaseRouteStore, SimulatedRouteControl

            return SimulatedRouteControl(DatabaseRouteStore())
        raise ValueError(f"unknown remediation adapter: {name}")

    def decision_clock(self, at: datetime, dataset_id: str = "") -> Clock:
        """The cached container can serve overlapping replays at different cutoffs."""
        if self.ports.live and dataset_id == f"live/{self.ports.live.service}":
            return SystemClock()
        return FixtureClock(at) if isinstance(self.clock, FixtureClock) else self.clock

    def decision_policy(self, dataset_id: str, policy: SloPolicy | None = None) -> SloPolicy:
        policy = policy or self.slo_policy()
        if self.ports.live and dataset_id == f"live/{self.ports.live.service}":
            return replace(policy, long_window_history="covered_v1")
        return policy

    def evaluate_slo(
        self, dataset_id: str, policy: Optional[SloPolicy] = None, as_of: Optional[datetime] = None
    ) -> SloEvaluation:
        dataset = self.metrics.describe(dataset_id)
        if as_of is not None and not (dataset.window.start <= as_of <= dataset.decision_time):
            raise ValueError("as_of must lie inside the telemetry window")
        return evaluate_dataset(
            self.metrics, self.decision_clock(as_of or dataset.decision_time, dataset_id),
            self.decision_policy(dataset_id, policy),
            dataset_id, self.ports.max_clock_skew, as_of
        )

    def diagnose(
        self, dataset_id: str, policy: Optional[SloPolicy] = None, *, as_of: Optional[datetime] = None,
    ) -> Diagnosis:
        return self.diagnosis_snapshot(dataset_id, policy, as_of=as_of)[1]

    @span("stage.attribute")
    def diagnosis_snapshot(
        self, dataset_id: str, policy: Optional[SloPolicy] = None, *, as_of: Optional[datetime] = None,
    ) -> tuple[Bundle, Diagnosis]:
        dataset = self.metrics.describe(dataset_id)
        clock = self.decision_clock(as_of or dataset.decision_time, dataset_id)
        return diagnosis_snapshot(
            self.metrics, self.logs, self.traces, self.changes, clock, self.decision_policy(dataset_id, policy),
            self.mechanisms(), dataset_id, self.ports.max_clock_skew, as_of=as_of,
        )

    def evaluate_service_slos(self, dataset_id: str):
        dataset = self.metrics.describe(dataset_id)
        return evaluate_services(
            self.metrics, self.decision_clock(dataset.decision_time, dataset_id), configuration.get("slo").source,
            dataset_id, self.ports.max_clock_skew,
        )


def build(ports: PortsConfig) -> Container:
    clock = FixtureClock(ports.clock_at) if ports.clock == "fixture" else SystemClock()
    audit_store = MemoryAuditStore() if ports.audit_store == "memory" else PostgresAuditStore()
    root = Path(ports.fixtures_root)
    root = root if root.is_absolute() else settings.BASE_DIR / root
    again = ports.fixtures_recheck_seconds
    compact_fixtures = Part1Fixtures(root, recheck_seconds=again)
    readers = [compact_fixtures, Part2Fixtures(root, recheck_seconds=again)]
    if ports.live:
        readers.append(LiveTelemetry(ports.live, SystemClock()))
    metrics = FixtureCatalog(readers)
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
    """Raises ConfigUnavailable while the ports file has never been valid. The failure
    is not cached: once the file is fixed the next request builds the container."""
    return build(configuration.get("ports"))
