"""The deterministic plan for a reviewed rules finding rests on the diagnosis saved with
the evidence, comes from the rules adapter and is used only after the output check."""
from dataclasses import replace

import pytest

from adapters.fixtures.evidence import build_packet
from adapters.fixtures.part2 import Part2Fixtures
from adapters.persistence import handoff
from adapters.reasoning.rules import RulesReasoning
from config.container import container
from core.domain.actions import ReasoningOutput
from core.reasoning.contract import build_request, check_output
from tests.conftest import FIXTURES

REVERT = "advanced/scenario-I"
NO_REVERT = "advanced/scenario-L"
INCIDENT = "0b0f6f0e-0000-4000-8000-000000000001"


def reviewed(packet, **changes):
    """The packet as the worker hands it to the planner after a named review."""
    return {**packet, "reviewed_finding": {**packet["rules_finding"], **changes}, "finding_revision": 1}


def test_a_confirmed_finding_gets_the_plan_the_diagnosis_shows_for_the_same_evidence():
    box = container()
    actions = set()
    for dataset_id in Part2Fixtures(FIXTURES).datasets():
        packet = build_packet(dataset_id)
        if packet["rules_finding"]["status"] != "finding":
            continue
        _, result = box.diagnosis_snapshot(dataset_id)
        ask = build_request(INCIDENT, result.attribution, box.ports.allowed_actions)
        shown = check_output(RulesReasoning().propose(ask).raw, ask).proposal

        request = handoff._plan_request(INCIDENT, reviewed(packet))
        assert set(request.facts) == set(ask.facts), dataset_id
        assert request.evidence_ids == tuple(packet["rules_finding"]["evidence_ids"])
        assert request.incident_id == INCIDENT and request.allowed_actions == tuple(box.ports.allowed_actions)

        proposal = handoff._rules_proposal(INCIDENT, reviewed(packet))
        plan = proposal["plan"]
        assert proposal["status"] == "proposal", dataset_id
        assert (plan["action"], plan["target"], plan["field"], plan["to_value"], plan["additional_changes"],
                plan["rationale"], plan["ladder_level"]) == (
            shown.action, shown.target, shown.field, shown.to_value, list(shown.additional_changes),
            shown.rationale, shown.ladder_level), dataset_id
        assert plan["evidence"] == packet["rules_finding"]["evidence_ids"]
        assert (proposal["action"], proposal["target"], proposal["summary"]) == (
            plan["action"], plan["target"], plan["rationale"])
        actions.add(plan["action"])
    assert actions == {"open_revert_pr", "escalate"}


def test_a_revert_plan_lists_each_reviewed_field_with_its_observed_and_previous_value():
    packet = build_packet("variants/latency-queueing")
    cause = packet["diagnosis"]["attribution"]["cause"]
    rows = {row["id"]: row for row in packet["evidence"]}
    assert len(cause["fields"]) == 2

    proposal = handoff._rules_proposal(INCIDENT, reviewed(packet))
    assert proposal["action"] == "open_revert_pr"
    assert proposal["change_ids"] == packet["rules_finding"]["change_ids"]
    assert proposal["patch"] == [{
        "change_id": field["change_id"], "target": cause["object"], "field": field["field"],
        "from_value": field["current_value"], "to_value": field["previous_value"],
        "base_revision": field["commit_sha"], "repository": rows[field["change_id"]].get("repository"),
        "path": rows[field["change_id"]].get("path"), "object_kind": rows[field["change_id"]].get("object_kind"),
    } for field in cause["fields"]]
    assert proposal["finding_revision"] == 1
    assert "provider" not in proposal and "review" not in proposal, "the worker adds what it knows"


def test_without_a_revert_candidate_the_plan_is_an_escalation_with_its_reason():
    packet = build_packet(NO_REVERT)
    proposal = handoff._rules_proposal(INCIDENT, reviewed(packet))
    assert (proposal["status"], proposal["action"]) == ("proposal", "escalate")
    assert proposal["patch"] == [] and proposal["change_ids"] == []
    assert proposal["summary"] == proposal["plan"]["rationale"]
    assert "no configuration change to revert" in proposal["summary"]


def test_a_correction_that_names_other_changes_is_escalated_with_that_reason():
    packet = build_packet(REVERT)
    finding = packet["rules_finding"]
    other = next(row["id"] for row in packet["evidence"]
                 if row["kind"] == "change" and row["id"] not in finding["change_ids"])
    cited = [item for item in finding["evidence_ids"] if item not in finding["change_ids"]] + [other]

    proposal = handoff._rules_proposal(INCIDENT, reviewed(packet, change_ids=[other], evidence_ids=cited))
    assert (proposal["status"], proposal["action"]) == ("proposal", "escalate")
    assert proposal["patch"] == []
    assert "did not attribute" in proposal["summary"]
    assert other in proposal["summary"] and finding["change_ids"][0] in proposal["summary"]
    assert proposal["evidence_ids"] == cited

    none_named = handoff._rules_proposal(INCIDENT, reviewed(packet, change_ids=[]))
    assert none_named["action"] == "escalate" and "did not attribute" in none_named["summary"]


def test_a_correction_that_keeps_the_attributed_changes_keeps_the_revert():
    packet = build_packet(REVERT)
    finding = packet["rules_finding"]
    dropped = next(item for item in finding["evidence_ids"][1:] if item not in finding["change_ids"])
    cited = [item for item in finding["evidence_ids"] if item != dropped]
    proposal = handoff._rules_proposal(INCIDENT, reviewed(packet, summary="Reworded by the reviewer.", evidence_ids=cited))
    assert proposal["action"] == "open_revert_pr"
    assert proposal["evidence_ids"] == cited, "the plan cites what the reviewer signed"


def test_evidence_saved_without_a_diagnosis_cannot_carry_a_revert():
    packet = build_packet(REVERT)
    del packet["diagnosis"]
    proposal = handoff._rules_proposal(INCIDENT, reviewed(packet))
    assert proposal["action"] == "escalate" and "not saved with this evidence" in proposal["summary"]


def test_a_plan_that_fails_the_output_check_is_not_a_proposal(monkeypatch):
    box = container()
    narrowed = replace(box, ports=replace(box.ports, allowed_actions=("apply_simulated_action",)))
    monkeypatch.setattr(handoff, "container", lambda: narrowed)
    result = handoff._rules_proposal(INCIDENT, reviewed(build_packet(REVERT)))
    assert result["status"] == "plan_rejected"
    assert [(item["layer"], item["code"]) for item in result["violations"]] == [("tool", "action-not-allowed")]
    assert not {"patch", "plan", "action"} & set(result)


def test_an_adapter_that_cannot_answer_gives_no_proposal(monkeypatch):
    monkeypatch.setattr(RulesReasoning, "propose",
                        lambda self, request: ReasoningOutput("rules", False, "", failure="ValueError: nothing to rest on"))
    result = handoff._rules_proposal(INCIDENT, reviewed(build_packet(REVERT)))
    assert result == {"status": "plan_unavailable", "failure": "ValueError: nothing to rest on"}


def test_the_rules_plan_never_asks_the_configured_adapter(monkeypatch):
    class Configured:
        def propose(self, request):
            pytest.fail("rules mode must not depend on the configured reasoning adapter")

    box = container()
    monkeypatch.setattr(handoff, "container", lambda: replace(box, reasoning=Configured()))
    assert handoff._rules_proposal(INCIDENT, reviewed(build_packet(REVERT)))["action"] == "open_revert_pr"
