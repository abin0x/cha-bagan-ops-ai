"""The agent's limits and tool allowlist, parsed and checked from config/agent.yaml.

A file with an unknown key, a value of the wrong type or a number outside its range is
rejected as a whole, so the last valid version stays in force.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Tuple

READ_TOOLS = ("query_metrics", "query_logs", "get_trace", "list_changes")
TERMINAL_TOOLS = ("propose_attribution", "propose_plan")
TOOL_NAMES = READ_TOOLS + TERMINAL_TOOLS

# name: (lowest, highest)
LIMITS = {
    "max_steps": (1, 100),
    "max_tool_calls": (1, 500),
    "max_tokens": (1_000, 1_000_000),
    "max_seconds": (1, 3_600),
    "max_identical_plans": (1, 50),
    "max_executed_actions_per_hour": (0, 100),
}


class AgentPolicyError(ValueError):
    """agent.yaml does not describe a usable agent policy."""


@dataclass(frozen=True)
class AgentPolicy:
    max_steps: int = 12
    max_tool_calls: int = 30
    max_tokens: int = 60_000
    max_seconds: int = 300
    max_identical_plans: int = 2
    max_executed_actions_per_hour: int = 3     # parsed and shown; nothing is executed by the agent yet
    allowed_tools: Tuple[str, ...] = TOOL_NAMES

    def budget(self) -> dict:
        return {name: getattr(self, name) for name in LIMITS}


def _mapping(raw: Any, where: str, keys: Tuple[str, ...], required: Tuple[str, ...]) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise AgentPolicyError(f"{where} must be a mapping")
    unknown = sorted(str(key) for key in set(raw) - set(keys))
    if unknown:
        raise AgentPolicyError(f"unknown key(s) in {where}: {unknown}")
    missing = [key for key in required if key not in raw]
    if missing:
        raise AgentPolicyError(f"{where} is missing {missing}")
    return raw


def _whole_number(raw: Any, where: str, lowest: int, highest: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise AgentPolicyError(f"{where} must be a whole number")
    if not lowest <= raw <= highest:
        raise AgentPolicyError(f"{where} must lie between {lowest} and {highest}")
    return raw


def parse_agent_policy(raw: Any) -> AgentPolicy:
    top = _mapping(raw, "the agent policy", ("version", "budget", "tools"), ("budget", "tools"))
    if "version" in top and top["version"] != 1:
        raise AgentPolicyError("version must be 1")
    budget = _mapping(top["budget"], "budget", tuple(LIMITS), tuple(LIMITS))
    values = {name: _whole_number(budget[name], f"budget.{name}", *LIMITS[name]) for name in LIMITS}
    tools = _mapping(top["tools"], "tools", ("allowed",), ("allowed",))
    allowed = tools["allowed"]
    if not isinstance(allowed, (list, tuple)) or not allowed or any(not isinstance(name, str) for name in allowed):
        raise AgentPolicyError("tools.allowed must be a non-empty list of tool names")
    unknown = [name for name in allowed if name not in TOOL_NAMES]
    if unknown:
        raise AgentPolicyError(f"tools.allowed: {unknown} not among {list(TOOL_NAMES)}")
    if len(set(allowed)) != len(allowed):
        raise AgentPolicyError("tools.allowed names a tool twice")
    return AgentPolicy(**values, allowed_tools=tuple(allowed))
