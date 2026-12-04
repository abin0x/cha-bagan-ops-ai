"""Reads config/ports.yaml and rejects anything it does not understand."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Optional

import yaml

CHOICES = {
    "clock": {"system", "fixture"},
    "metrics_query": {"fixture"},
    "reasoning": {"rules", "fault"},
    "audit_store": {"postgres", "memory"},
}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class PortsConfig:
    clock: str
    clock_at: Optional[datetime]
    max_clock_skew: timedelta
    audit_store: str
    metrics_query: str = "fixture"
    fixtures_root: str = "fixtures"
    reasoning: str = "rules"
    faults_file: str = "fixtures/agentic/llm-faults.json"
    allowed_actions: tuple = ("open_revert_pr", "apply_simulated_action", "escalate")


def parse_ports(data: Mapping[str, Any]) -> PortsConfig:
    if not isinstance(data, Mapping):
        raise ConfigError("ports configuration must be a mapping")
    unknown = set(data) - set(CHOICES)
    if unknown:
        raise ConfigError(f"unknown port(s) in configuration: {sorted(unknown)}")
    # Phase 2 configurations had no reasoning entry. Keep their other choices.
    data = {"reasoning": {"adapter": "rules"}, **data}
    chosen = {}
    for port, allowed in CHOICES.items():
        section = data.get(port)
        if not isinstance(section, Mapping) or "adapter" not in section:
            raise ConfigError(f"port {port!r} needs an 'adapter' entry")
        adapter = section["adapter"]
        if adapter not in allowed:
            raise ConfigError(f"port {port!r}: unknown adapter {adapter!r}; choose one of {sorted(allowed)}")
        chosen[port] = adapter

    clock_at = None
    if chosen["clock"] == "fixture":
        raw = data["clock"].get("at")
        if not raw:
            raise ConfigError("clock adapter 'fixture' needs an 'at' timestamp")
        try:
            clock_at = datetime.fromisoformat(str(raw))
        except ValueError as exc:
            raise ConfigError(f"clock.at is not an ISO 8601 timestamp: {raw!r}") from exc
        if clock_at.utcoffset() is None:
            raise ConfigError("clock.at must carry a UTC offset")
    skew = data["clock"].get("max_skew_seconds", 300)
    if isinstance(skew, bool) or not isinstance(skew, (int, float)) or skew < 0:
        raise ConfigError("clock.max_skew_seconds must be a number of seconds, zero or more")
    return PortsConfig(
        clock=chosen["clock"],
        clock_at=clock_at,
        max_clock_skew=timedelta(seconds=skew),
        audit_store=chosen["audit_store"],
        metrics_query=chosen["metrics_query"],
        fixtures_root=str(data["metrics_query"].get("root", "fixtures")),
        reasoning=chosen["reasoning"],
        faults_file=str(data["reasoning"].get("faults_file", "fixtures/agentic/llm-faults.json")),
        allowed_actions=tuple(data["reasoning"].get("allowed_actions") or ("escalate",)),
    )


def load_ports(path: Path) -> PortsConfig:
    with open(path, encoding="utf-8") as handle:
        return parse_ports(yaml.safe_load(handle))
