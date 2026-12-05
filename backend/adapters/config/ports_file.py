"""Reads config/ports.yaml and rejects anything it does not understand."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import os
from pathlib import Path
from typing import Any, Mapping, Optional

import yaml

from adapters.live_telemetry import LiveConfig

CHOICES = {
    "clock": {"system", "fixture"},
    "metrics_query": {"fixture", "live"},
    "reasoning": {"rules", "fault"},
    "audit_store": {"postgres", "memory"},
    "remediation": {"simulated"},
}
LOOPS = ("single_shot", "agent")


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
    fixtures_recheck_seconds: float = 1.0
    reasoning: str = "rules"
    faults_file: str = "fixtures/agentic/llm-faults.json"
    allowed_actions: tuple = ("open_revert_pr", "apply_simulated_action", "escalate")
    live: LiveConfig | None = None
    remediation_adapter: str = "simulated"
    reasoning_loop: str = "single_shot"     # single_shot: one model request per job; agent: the bounded tool loop


def _live_config(metrics: Mapping[str, Any]) -> LiveConfig:
    live = metrics.get("live", {})
    if not isinstance(live, Mapping):
        raise ConfigError("metrics_query.live must be a mapping")
    names = live.get("metrics", ())
    if not isinstance(names, (list, tuple)) or not all(isinstance(name, str) for name in names):
        raise ConfigError("metrics_query.live.metrics must be a list of metric names")
    change_directory = os.environ.get("LIVE_CHANGE_DIRECTORY") or live.get("change_directory")
    try:
        return LiveConfig(
            os.environ.get("LIVE_PROMETHEUS_ORIGIN") or str(live.get("prometheus", "http://127.0.0.1:9090")),
            os.environ.get("LIVE_LOKI_ORIGIN") or str(live.get("loki", "http://127.0.0.1:3100")),
            os.environ.get("LIVE_TEMPO_ORIGIN") or str(live.get("tempo", "http://127.0.0.1:3200")),
            str(live.get("service", "payments-api")), str(live.get("owner", "payments")), tuple(names),
            Path(change_directory) if change_directory else None,
        )
    except (ValueError, TypeError) as exc:
        raise ConfigError(str(exc)) from exc


def parse_ports(data: Mapping[str, Any]) -> PortsConfig:
    if not isinstance(data, Mapping):
        raise ConfigError("ports configuration must be a mapping")
    unknown = set(data) - set(CHOICES)
    if unknown:
        raise ConfigError(f"unknown port(s) in configuration: {sorted(unknown)}")
    # Phase 2 configurations had no reasoning entry. Keep their other choices.
    data = {"reasoning": {"adapter": "rules"}, "remediation": {"adapter": "simulated"}, **data}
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
    recheck = data["metrics_query"].get("recheck_seconds", 1)
    if isinstance(recheck, bool) or not isinstance(recheck, (int, float)) or recheck < 0:
        raise ConfigError("metrics_query.recheck_seconds must be a number of seconds, zero or more")
    loop = data["reasoning"].get("loop", "single_shot")
    if loop not in LOOPS:
        raise ConfigError(f"reasoning.loop must be one of {list(LOOPS)}")
    return PortsConfig(
        clock=chosen["clock"],
        clock_at=clock_at,
        max_clock_skew=timedelta(seconds=skew),
        audit_store=chosen["audit_store"],
        metrics_query=chosen["metrics_query"],
        fixtures_root=str(data["metrics_query"].get("root", "fixtures")),
        fixtures_recheck_seconds=float(recheck),
        reasoning=chosen["reasoning"],
        faults_file=str(data["reasoning"].get("faults_file", "fixtures/agentic/llm-faults.json")),
        allowed_actions=tuple(data["reasoning"].get("allowed_actions") or ("escalate",)),
        live=_live_config(data["metrics_query"]) if chosen["metrics_query"] == "live" else None,
        remediation_adapter=chosen["remediation"],
        reasoning_loop=loop,
    )


def load_ports(path: Path) -> PortsConfig:
    with open(path, encoding="utf-8") as handle:
        return parse_ports(yaml.safe_load(handle))
