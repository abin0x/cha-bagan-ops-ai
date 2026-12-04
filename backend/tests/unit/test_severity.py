"""Severity follows impact and the alert route, never the amount of log output."""
from datetime import timedelta

import pytest

from adapters.clock.clocks import FixtureClock, SystemClock
from adapters.config.mechanisms_file import load_mechanisms
from core.decision.time_base import TimeBasesDiffer
from core.usecases.diagnose import diagnose
from tests.conftest import ROOT, make_rows
from tests.unit.test_attribution import Bare

SKEW = timedelta(minutes=5)


@pytest.fixture(scope="module")
def table():
    return load_mechanisms(ROOT / "config" / "mechanisms.yaml")


@pytest.fixture(scope="module")
def diagnose_for(fixtures, policy, table):
    def run(dataset_id, using=None):
        clock = FixtureClock(fixtures.describe(dataset_id).decision_time)
        return diagnose(fixtures, fixtures, fixtures, fixtures, clock, using or policy, table, dataset_id, SKEW)

    return run


def test_a_page_is_sev_1(diagnose_for):
    result = diagnose_for("corrected/scenario-A")
    assert result.report.alert.route == "page"
    assert result.severity.level == "SEV-1"


def test_the_same_data_at_99_percent_is_sev_2(diagnose_for, policy):
    result = diagnose_for("corrected/scenario-A", using=policy.with_objective("0.99"))
    assert result.report.alert.route == "ticket"
    assert result.severity.level == "SEV-2"


def test_a_ticket_level_burn_is_sev_2(diagnose_for):
    assert diagnose_for("original/scenario-B").severity.level == "SEV-2"
    assert diagnose_for("corrected/scenario-C").severity.level == "SEV-2"


def test_a_failing_canary_with_no_burn_is_still_sev_2(diagnose_for):
    result = diagnose_for("corrected/scenario-B")
    assert result.report.alert.route == "none"
    assert result.severity.level == "SEV-2"
    assert any("canary" in reason for reason in result.severity.reasons)


def test_one_crashed_replica_with_no_burn_is_sev_2_and_names_the_pod(diagnose_for):
    result = diagnose_for("corrected/scenario-E")
    assert result.report.alert.route == "none"
    assert result.severity.level == "SEV-2"
    assert any(result.attribution.cause.object in reason for reason in result.severity.reasons)
    assert any("1 of 6" in reason for reason in result.severity.reasons)


def test_a_failed_remediation_pages(diagnose_for):
    result = diagnose_for("corrected/scenario-H")
    assert result.severity.level == "SEV-1"
    assert result.attribution.repeat_allowed is False


def test_d_carries_its_three_amplification_numbers(diagnose_for):
    result = diagnose_for("corrected/scenario-D")
    assert result.amplification.attempts_per_failed_request == 3
    assert round(float(result.amplification.load_amplification), 2) == 1.08
    assert round(float(result.amplification.failed_attempt_rate), 3) == 0.111


def test_no_failures_means_no_severity(policy, table, window):
    source = Bare(make_rows(window.window.start, [(0, 100, 0)]), window)
    result = diagnose(source, source, source, source, FixtureClock(window.decision_time), policy, table, "synthetic", SKEW)
    assert result.severity.level is None


def test_errors_inside_the_objective_with_no_mechanism_are_not_an_incident(policy, table, window):
    source = Bare(make_rows(window.window.start, [(0, 99999, 1)]), window)
    result = diagnose(source, source, source, source, FixtureClock(window.decision_time), policy, table, "synthetic", SKEW)
    assert result.report.alert.route == "none"
    assert result.attribution.status == "WITHIN_OBJECTIVE"
    assert result.severity.level is None
    assert result.severity.incident is False


def test_the_level_for_each_fact_comes_from_configuration(policy, table, window):
    from dataclasses import replace

    from core.decision.severity_rules import parse_severity

    source = Bare(make_rows(window.window.start, [(0, 80, 20)]), window)
    clock = FixtureClock(window.decision_time)
    shipped = diagnose(source, source, source, source, clock, policy, table, "synthetic", SKEW)
    assert shipped.severity.level == "SEV-1"
    relaxed = replace(table, severity=parse_severity({"rules": [{"when": "page_tier_firing", "level": "SEV-2"}]}))
    assert diagnose(source, source, source, source, clock, policy, relaxed, "synthetic", SKEW).severity.level == "SEV-2"


def test_a_fact_with_no_rule_gives_no_level(policy, table, window):
    from dataclasses import replace

    from core.decision.severity_rules import parse_severity

    source = Bare(make_rows(window.window.start, [(0, 80, 20)]), window)
    only_canary = replace(table, severity=parse_severity({"rules": [{"when": "canary_failing", "level": "SEV-2"}]}))
    result = diagnose(source, source, source, source, FixtureClock(window.decision_time), policy, only_canary, "synthetic", SKEW)
    assert result.severity.level is None


@pytest.mark.parametrize("bad", [
    {"rules": []},
    {"rules": [{"when": "log_volume", "level": "SEV-1"}]},
    {"rules": [{"when": "page_tier_firing", "level": "urgent"}]},
    {"rules": [{"when": "page_tier_firing"}]},
    {"levels": {}},
    ["SEV-1"],
])
def test_bad_severity_rules_are_rejected(bad):
    from core.decision.severity_rules import SeverityConfigError, parse_severity

    with pytest.raises(SeverityConfigError):
        parse_severity(bad)


def test_diagnosis_is_refused_under_the_wall_clock(fixtures, policy, table):
    with pytest.raises(TimeBasesDiffer):
        diagnose(fixtures, fixtures, fixtures, fixtures, SystemClock(), policy, table, fixtures.datasets()[0], SKEW)
