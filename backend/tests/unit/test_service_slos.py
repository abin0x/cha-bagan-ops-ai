"""Every service on the edge path has an SLO; services off it are reported on their
internal metrics only. Service names come from the directory in the dataset, not from code."""
from datetime import timedelta

import pytest

from adapters.clock.clocks import FixtureClock
from adapters.config.slo_file import load_policy_source
from core.slo.policy import PolicyError, parse_policy
from core.usecases.slo import evaluate_services
from tests.conftest import ROOT

SKEW = timedelta(minutes=5)


@pytest.fixture(scope="module")
def source():
    return load_policy_source(ROOT / "config" / "slo.yaml")


def run(fixtures, source, dataset_id):
    info = fixtures.describe(dataset_id)
    return evaluate_services(fixtures, FixtureClock(info.decision_time), source, dataset_id, SKEW)


def test_directory_comes_from_the_dataset(fixtures):
    directory = fixtures.services("original/scenario-A")
    assert len(directory) == 8
    assert sum(1 for s in directory if s.edge_path) == 5
    assert all(s.owner for s in directory)


def test_every_edge_path_service_gets_a_policy(fixtures, source):
    for entry in fixtures.services("original/scenario-A"):
        if entry.edge_path:
            policy = parse_policy(source, entry.id)
            assert policy.service == entry.id
            assert 0 < policy.objective <= 1


def test_a_renamed_edge_service_still_gets_the_defaults(source):
    policy = parse_policy(source, "some-service-nobody-configured")
    assert policy.service == "some-service-nobody-configured"
    assert policy.objective == parse_policy(source).objective


def test_without_defaults_an_unconfigured_service_is_an_error(source):
    stripped = {k: v for k, v in source.items() if k != "edge_defaults"}
    with pytest.raises(PolicyError):
        parse_policy(stripped, "some-service-nobody-configured")


def test_each_service_is_reported_on_the_right_basis(fixtures, source):
    result = run(fixtures, source, "original/scenario-A")
    directory = {s.id: s for s in fixtures.services("original/scenario-A")}
    assert {r.service for r in result} == set(directory)
    for item in result:
        if not directory[item.service].edge_path:
            assert item.basis == "internal_metrics_only"
            assert item.report is None
        elif item.report.total_rows:
            assert item.basis == "edge_requests"
        else:
            assert item.basis == "no_edge_observations"


def test_the_service_with_edge_requests_matches_the_single_report(fixtures, source, report_for):
    result = run(fixtures, source, "original/scenario-C")
    measured = [r for r in result if r.basis == "edge_requests"]
    assert len(measured) == 1
    whole = report_for("original/scenario-C")
    assert (measured[0].report.errors, measured[0].report.valid) == (whole.errors, whole.valid)


def test_an_edge_service_with_no_observations_has_no_invented_numbers(fixtures, source):
    result = run(fixtures, source, "original/scenario-A")
    silent = [r for r in result if r.basis == "no_edge_observations"]
    assert silent
    for item in silent:
        assert item.report.valid == 0
        assert item.report.burn.status == "no_requests"
        assert item.report.alert.route == "none"


def test_internal_series_are_listed_for_the_services_they_name(fixtures, source):
    result = run(fixtures, source, "original/scenario-A")
    named = {r.service: r.internal_series for r in result}
    assert any(named.values())
    for service, series in named.items():
        for item in series:
            assert service in " ".join(str(v) for v in item.labels.values())
