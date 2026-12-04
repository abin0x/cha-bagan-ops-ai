"""Reads the SLO policy file. The rules for what it may contain live in the core."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

import yaml

from core.slo.policy import SloPolicy, parse_policy


def load_policy(path: Path, service: Optional[str] = None) -> SloPolicy:
    with open(path, encoding="utf-8") as handle:
        return parse_policy(yaml.safe_load(handle), service)


@dataclass(frozen=True)
class SloFile:
    """The file as a whole, already checked: the edge policy and the source for per-service ones."""

    policy: SloPolicy
    source: Mapping[str, Any]


def load_slo(path: Path) -> SloFile:
    """Read and validate everything the file can be asked for, so that a mistake in any
    part of it is found when the file is loaded and not later, in the middle of a request."""
    with open(path, encoding="utf-8") as handle:
        source = yaml.safe_load(handle)
    policy = parse_policy(source)
    services = source.get("services")
    for name in services if isinstance(services, Mapping) else ():
        parse_policy(source, str(name))
    if source.get("edge_defaults"):
        parse_policy(source, "any-other-edge-service")
    return SloFile(policy, source)


def load_policy_source(path: Path) -> Mapping[str, Any]:
    """The whole file, for building one policy per service."""
    with open(path, encoding="utf-8") as handle:
        return yaml.safe_load(handle)
