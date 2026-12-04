"""Composition root: the one place that knows which adapter serves which port."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from django.conf import settings

from adapters.clock.clocks import FixtureClock, SystemClock
from adapters.config.ports_file import PortsConfig, load_ports
from adapters.persistence.event_store import MemoryAuditStore, PostgresAuditStore
from core.ports import AuditStore, Clock


@dataclass(frozen=True)
class Container:
    ports: PortsConfig
    clock: Clock
    audit_store: AuditStore


def build(ports: PortsConfig) -> Container:
    clock = FixtureClock(ports.clock_at) if ports.clock == "fixture" else SystemClock()
    audit_store = MemoryAuditStore() if ports.audit_store == "memory" else PostgresAuditStore()
    return Container(ports=ports, clock=clock, audit_store=audit_store)


@lru_cache(maxsize=1)
def container() -> Container:
    return build(load_ports(settings.PORTS_CONFIG))
