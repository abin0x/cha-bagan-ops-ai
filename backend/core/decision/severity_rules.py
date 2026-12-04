"""Severity rules as configuration: which computed fact gives which level.

The facts are fixed (the code knows how to establish each one); which level a fact
means, and in which order they are tried, is configuration.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Tuple

FACTS = (
    "page_tier_firing",      # an availability tier whose action is "page" is firing
    "ticket_tier_firing",    # an availability tier is firing and none of them pages
    "latency_tier_firing",   # a tier of the latency indicator is firing
    "workload_down",         # the cause is a workload: part of the fleet is not serving
    "canary_failing",        # the cause is confined to a canary
    "mechanism_active",      # a known failure mechanism is visible, with no tier firing
    "errors_present",        # failed requests exist and nothing above applies
)
_LEVEL = re.compile(r"^SEV-\d$")


class SeverityConfigError(ValueError):
    pass


@dataclass(frozen=True)
class SeverityRules:
    rules: Tuple[Tuple[str, str], ...]   # (fact, level), tried in order; the first true fact decides


DEFAULT_RULES = SeverityRules((
    ("page_tier_firing", "SEV-1"),
    ("ticket_tier_firing", "SEV-2"),
    ("latency_tier_firing", "SEV-2"),
    ("workload_down", "SEV-2"),
    ("canary_failing", "SEV-2"),
    ("mechanism_active", "SEV-3"),
))


def parse_severity(raw: Any) -> SeverityRules:
    if raw is None:
        return DEFAULT_RULES
    if not isinstance(raw, Mapping) or set(raw) - {"rules"}:
        raise SeverityConfigError("severity must be a mapping with one key: rules")
    items = raw.get("rules")
    if isinstance(items, str) or not isinstance(items, (list, tuple)) or not items:
        raise SeverityConfigError("severity.rules must be a list with at least one rule")
    parsed = []
    for item in items:
        if not isinstance(item, Mapping) or set(item) != {"when", "level"}:
            raise SeverityConfigError(f"a severity rule needs exactly a when and a level: {item!r}")
        if item["when"] not in FACTS:
            raise SeverityConfigError(f"unknown severity fact {item['when']!r}; known: {list(FACTS)}")
        if not _LEVEL.match(str(item["level"])):
            raise SeverityConfigError(f"severity level must look like SEV-1, got {item['level']!r}")
        parsed.append((str(item["when"]), str(item["level"])))
    return SeverityRules(tuple(parsed))
