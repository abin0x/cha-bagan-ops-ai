"""R3: the affected set as a list of services and routes, with the user-visible request
count and error rate, built from the same rows and exclusions as the indicator."""
from fractions import Fraction

import pytest

from adapters.presenters import affected_set
from core.slo.engine import evaluate
from core.slo.policy import parse_policy
from tests.conftest import make_rows

DATASETS = [f"{group}/scenario-{name}" for group in ("original", "corrected") for name in "ABCDEFGH"]


@pytest.mark.parametrize("dataset_id", DATASETS)
def test_the_routes_add_up_to_the_indicator(report_for, dataset_id):
    report = report_for(dataset_id)
    routes = report.impact.routes
    assert sum(r.requests for r in routes) == report.valid
    assert sum(r.errors for r in routes) == report.errors
    assert sum(r.excluded for r in routes) == report.excluded


def test_a_names_every_route_it_fails_with_its_own_rate(report_for):
    impact = report_for("corrected/scenario-A").impact
    assert impact.basis == "request_rows"
    assert [s.service for s in impact.affected_services] == ["payments-api"]
    assert len(impact.affected_routes) == len(impact.routes) == 3
    for route in impact.routes:
        assert route.error_rate == Fraction(route.errors, route.requests)
        assert route.error_rate > impact.allowed_error_rate
    worst_first = [r.errors for r in impact.routes]
    assert worst_first == sorted(worst_first, reverse=True)


def test_a_failing_canary_is_shown_beside_its_route_and_affects_nothing(report_for):
    impact = report_for("corrected/scenario-B").impact
    assert impact.affected_routes == ()
    assert impact.affected_services == ()
    assert all(r.excluded_errors > 0 for r in impact.routes)
    assert all(r.errors < r.excluded_errors for r in impact.routes)


def test_b_as_first_written_is_above_the_objective_on_every_route(report_for):
    impact = report_for("original/scenario-B").impact
    assert len(impact.affected_routes) == 3


def test_a_few_failures_inside_the_objective_affect_no_route(report_for):
    impact = report_for("corrected/scenario-E").impact
    assert impact.errors > 0
    assert impact.affected_routes == ()


def test_the_objective_moves_the_line(window):
    rows = make_rows(window.window.start, [(0, 995, 5)])      # 0.5% failed
    body = {"edge_path": True, "window_days": 30}
    def ladder(objective):
        return parse_policy({
            "services": {"svc": {**body, "objective": objective}},
            "burn_rate_ladder": [{"tier": 1, "long": "1h", "short": "5m", "factor": 14.4}],
        })
    assert evaluate(rows, ladder(0.999), window).impact.affected_routes
    assert not evaluate(rows, ladder(0.99), window).impact.affected_routes


def test_a_sev_1_names_the_threshold_it_crossed(fixtures, policy):
    from datetime import timedelta

    from adapters.clock.clocks import FixtureClock
    from adapters.config.mechanisms_file import load_mechanisms
    from core.usecases.diagnose import diagnose
    from tests.conftest import ROOT

    table = load_mechanisms(ROOT / "config" / "mechanisms.yaml")
    clock = FixtureClock(fixtures.describe("corrected/scenario-A").decision_time)
    result = diagnose(fixtures, fixtures, fixtures, fixtures, clock, policy, table, "corrected/scenario-A",
                      timedelta(minutes=5))
    assert result.severity.level == "SEV-1"
    tier_one = next(t.factor for t in policy.tiers if t.tier == 1)
    assert any(f"tier 1 (threshold {float(tier_one):g}×)" in reason for reason in result.severity.reasons)


def test_user_count_is_unknown_and_says_why(report_for):
    body = affected_set(report_for("corrected/scenario-A").impact)
    assert body["users"] is None
    assert "no user or session id" in body["users_text"]
    assert body["affected_services"] == ["payments-api"]
    assert {r["route"] for r in body["affected_routes"]} == {r["route"] for r in body["routes"]}
