"""Reads the agent policy file. The rules for what it may contain live in the core."""
from __future__ import annotations

from pathlib import Path

import yaml

from core.agent.policy import AgentPolicy, parse_agent_policy


def load_agent(path: Path) -> AgentPolicy:
    with open(path, encoding="utf-8") as handle:
        return parse_agent_policy(yaml.safe_load(handle))
