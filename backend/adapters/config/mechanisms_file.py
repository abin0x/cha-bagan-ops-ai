"""Reads the mechanism table. What it may contain is decided in the core."""
from __future__ import annotations

from pathlib import Path

import yaml

from core.attribution.engine import MechanismTable, parse_mechanisms


def load_mechanisms(path: Path) -> MechanismTable:
    with open(path, encoding="utf-8") as handle:
        return parse_mechanisms(yaml.safe_load(handle))
