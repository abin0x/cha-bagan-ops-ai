"""agent.yaml: the agent's budget and tool allowlist, checked when read."""
import copy

import pytest
import yaml

from core.agent.policy import TOOL_NAMES, AgentPolicyError, parse_agent_policy
from tests.conftest import ROOT

SHIPPED = yaml.safe_load((ROOT / "config" / "agent.yaml").read_text(encoding="utf-8"))


def edited(change):
    document = copy.deepcopy(SHIPPED)
    change(document)
    return document


def test_the_shipped_file_holds_the_statement_budget():
    policy = parse_agent_policy(SHIPPED)
    assert policy.budget() == {
        "max_steps": 12, "max_tool_calls": 30, "max_tokens": 60_000, "max_seconds": 300,
        "max_identical_plans": 2, "max_executed_actions_per_hour": 3,
    }
    assert policy.allowed_tools == TOOL_NAMES
    assert (policy.approval_timeout_minutes, policy.on_approval_timeout) == (10, "escalate")


def test_the_policy_reads_back_as_the_file_sections():
    policy = parse_agent_policy(SHIPPED)
    assert policy.to_dict() == {
        "budget": policy.budget(),
        "tools": {"allowed": list(TOOL_NAMES)},
        "approvals": {"timeout_minutes": 10, "on_timeout": "escalate"},
    }


def test_the_approvals_section_may_be_left_out():
    policy = parse_agent_policy(edited(lambda d: d.pop("approvals")))
    assert (policy.approval_timeout_minutes, policy.on_approval_timeout) == (10, "escalate")


BAD = {
    "unknown top key": (lambda d: d.update(budgets={}), "unknown key"),
    "unknown budget key": (lambda d: d["budget"].update(max_stepz=5), "unknown key"),
    "missing budget key": (lambda d: d["budget"].pop("max_tokens"), "missing"),
    "text for a number": (lambda d: d["budget"].update(max_steps="twelve"), "max_steps"),
    "true for a number": (lambda d: d["budget"].update(max_tool_calls=True), "max_tool_calls"),
    "fraction for a count": (lambda d: d["budget"].update(max_identical_plans=2.5), "max_identical_plans"),
    "zero steps": (lambda d: d["budget"].update(max_steps=0), "between"),
    "too many seconds": (lambda d: d["budget"].update(max_seconds=86_400), "between"),
    "negative actions": (lambda d: d["budget"].update(max_executed_actions_per_hour=-1), "between"),
    "unknown tool": (lambda d: d["tools"].update(allowed=["query_metrics", "run_shell"]), "run_shell"),
    "empty allowlist": (lambda d: d["tools"].update(allowed=[]), "non-empty"),
    "tool named twice": (lambda d: d["tools"].update(allowed=["get_trace", "get_trace"]), "twice"),
    "budget not a mapping": (lambda d: d.update(budget=[1, 2]), "mapping"),
    "other version": (lambda d: d.update(version=2), "version"),
    "unknown approvals key": (lambda d: d["approvals"].update(auto_approve=True), "unknown key"),
    "approval timeout as text": (lambda d: d["approvals"].update(timeout_minutes="ten"), "timeout_minutes"),
    "approval timeout of zero": (lambda d: d["approvals"].update(timeout_minutes=0), "between"),
    "approve on timeout": (lambda d: d["approvals"].update(on_timeout="approve"), "on_timeout"),
}


@pytest.mark.parametrize("case", sorted(BAD))
def test_a_bad_file_is_rejected_with_a_reason(case):
    change, expected = BAD[case]
    with pytest.raises(AgentPolicyError) as raised:
        parse_agent_policy(edited(change))
    assert expected in str(raised.value)


def test_a_narrower_allowlist_is_kept():
    policy = parse_agent_policy(edited(lambda d: d["tools"].update(allowed=["query_logs", "propose_attribution"])))
    assert policy.allowed_tools == ("query_logs", "propose_attribution")


def test_not_a_mapping_is_rejected():
    with pytest.raises(AgentPolicyError):
        parse_agent_policy(["budget"])
