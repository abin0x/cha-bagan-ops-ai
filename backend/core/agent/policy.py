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
APPROVAL_TIMEOUT_MINUTES = (1, 1_440)
ON_APPROVAL_TIMEOUT = ("escalate",)      # an approval that times out never approves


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
    approval_timeout_minutes: int = 10          # parsed and shown; read by whoever waits for an approval
    on_approval_timeout: str = "escalate"

    def budget(self) -> dict:
        return {name: getattr(self, name) for name in LIMITS}

    def to_dict(self) -> dict:
        """The file's sections, as checked: budget, tools and approvals."""
        return {
            "budget": self.budget(),
            "tools": {"allowed": list(self.allowed_tools)},
            "approvals": {"timeout_minutes": self.approval_timeout_minutes, "on_timeout": self.on_approval_timeout},
        }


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
    top = _mapping(raw, "the agent policy", ("version", "budget", "tools", "approvals"), ("budget", "tools"))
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
    approvals = _mapping(top.get("approvals", {}), "approvals", ("timeout_minutes", "on_timeout"), ())
    timeout = _whole_number(approvals.get("timeout_minutes", 10), "approvals.timeout_minutes", *APPROVAL_TIMEOUT_MINUTES)
    on_timeout = approvals.get("on_timeout", "escalate")
    if on_timeout not in ON_APPROVAL_TIMEOUT:
        raise AgentPolicyError(f"approvals.on_timeout must be one of {list(ON_APPROVAL_TIMEOUT)}")
    return AgentPolicy(**values, allowed_tools=tuple(allowed), approval_timeout_minutes=timeout,
                       on_approval_timeout=on_timeout)
