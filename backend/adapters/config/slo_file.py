"""Reads the SLO policy file. The rules for what it may contain live in the core."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Optional

import yaml

from core.slo.policy import SloPolicy, parse_policy


def load_policy(path: Path, service: Optional[str] = None) -> SloPolicy:
    with open(path, encoding="utf-8") as handle:
        return parse_policy(yaml.safe_load(handle), service)


def load_policy_source(path: Path) -> Mapping[str, Any]:
    """The whole file, for building one policy per service."""
    with open(path, encoding="utf-8") as handle:
        return yaml.safe_load(handle)
