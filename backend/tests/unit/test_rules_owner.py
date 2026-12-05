"""The owner of a rules finding comes from the service directory, or its absence is stated."""
import json

import pytest

from adapters.fixtures.evidence import build_packet
from adapters.fixtures.part2 import Part2Fixtures
from adapters.reasoning.contracts import ReasoningFailure, validate_rules_finding
from core.domain.dataset import ServiceEntry
from tests.conftest import FIXTURES

DATASET = "advanced/scenario-I"
GAP = "owner not established"


def owner_gaps(packet):
    return [gap for gap in packet["gaps"] if GAP in gap]


def with_directory(monkeypatch, *entries):
    monkeypatch.setattr(Part2Fixtures, "services", lambda self, dataset_id: list(entries))


PART_TWO_DATASETS = Part2Fixtures(FIXTURES).datasets()


def test_every_part_two_dataset_is_listed():
    assert len(PART_TWO_DATASETS) >= 19


@pytest.mark.parametrize("dataset_id", PART_TWO_DATASETS)
def test_every_dataset_without_a_service_directory_states_the_gap_and_leaves_no_blank_owner(dataset_id):
    packet = build_packet(dataset_id)
    finding = packet["rules_finding"]
    assert packet["directory"] == []
    assert finding["owner"] is None, dataset_id
    assert len(owner_gaps(packet)) == 1 and "no service directory" in owner_gaps(packet)[0], dataset_id
    assert validate_rules_finding(finding, packet) == finding
    assert packet == json.loads(json.dumps(packet))


def test_the_owner_is_the_directory_owner_of_the_failing_scope(monkeypatch):
    scope = build_packet(DATASET)["scope"]
    with_directory(monkeypatch, ServiceEntry("another-service", "TEAM-OTHER", False),
                   ServiceEntry(scope, "TEAM-EXAMPLE", True))
    packet = build_packet(DATASET)
    assert packet["scope"] == scope
    assert packet["rules_finding"]["owner"] == "TEAM-EXAMPLE"
    assert owner_gaps(packet) == []
    assert validate_rules_finding(packet["rules_finding"], packet)["owner"] == "TEAM-EXAMPLE"


@pytest.mark.parametrize(("entry", "reason"), [
    (lambda scope: ServiceEntry(scope, "", True), "names no owner"),
    (lambda scope: ServiceEntry("another-service", "TEAM-OTHER", False), "does not list"),
])
def test_a_directory_without_an_owner_for_the_scope_states_the_gap(monkeypatch, entry, reason):
    scope = build_packet(DATASET)["scope"]
    with_directory(monkeypatch, entry(scope))
    packet = build_packet(DATASET)
    assert packet["rules_finding"]["owner"] is None
    gap, = owner_gaps(packet)
    assert reason in gap and scope in gap
    assert validate_rules_finding(packet["rules_finding"], packet)["owner"] is None


def test_an_owner_the_directory_does_not_name_is_still_refused(monkeypatch):
    packet = build_packet(DATASET)
    with pytest.raises(ReasoningFailure, match="unsupported_owner_or_alternative"):
        validate_rules_finding({**packet["rules_finding"], "owner": "TEAM-INVENTED"}, packet)
    with pytest.raises(ReasoningFailure, match="invalid_output_value"):
        validate_rules_finding({**packet["rules_finding"], "owner": 7}, packet)
