"""Reads the safety policy file. The rules for what it may contain live in the core."""
from __future__ import annotations

from pathlib import Path

import yaml

from core.safety.policy import SafetyPolicy, parse_safety


def load_safety(path: Path) -> SafetyPolicy:
    with open(path, encoding="utf-8") as handle:
        return parse_safety(yaml.safe_load(handle))
