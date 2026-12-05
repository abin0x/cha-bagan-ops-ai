"""R1: the error budget of the 30-day window and what is left of it, recomputed from the
same stored rows when the objective changes."""
from datetime import timedelta
from fractions import Fraction

import pytest

from adapters.presenters import error_budget as present
from core.slo.budget import error_budget
from core.slo.engine import evaluate
from core.slo.policy import PolicyError, parse_policy
from tests.conftest import make_rows

MONTH = timedelta(days=30)


def source(**body):
    service = {"edge_path": True, "objective": 0.999, "window_days": 30, **body}
    return {
        "services": {"svc": service},
        "exclusions": [{"id": "canary-route", "match": {"is_canary": True}}],
        "burn_rate_ladder": [{"tier": 1, "long": "1h", "short": "5m", "factor": 14.4, "action": "page"}],
    }


def test_a_burn_of_one_for_the_whole_window_spends_exactly_the_budget():
    budget = error_budget(1, 1000, Fraction(1, 1000), MONTH, MONTH, Fraction(0))
    assert budget.spent == 1
    assert budget.remaining == 0
    assert budget.exhausted
    assert budget.time_left == timedelta(0)


def test_spent_is_the_burn_times_the_covered_share_of_the_window(window):
    rows = make_rows(window.window.start, [(s, 99, 1) for s in range(0, 300, 60)])   # 1% failed
    report = evaluate(rows, parse_policy(source()), window)
    budget = report.error_budget
    assert report.burn.value == 10
    assert budget.observed == timedelta(minutes=5)
    assert budget.spent == 10 * Fraction(5, 30 * 24 * 60)
    assert budget.remaining == 1 - budget.spent
    # 500 requests in 5 minutes is 4,320,000 in 30 days; 0.1% of that is the budget
    assert budget.allowed_failures == 4320
    # at 10x a whole budget lasts 3 days; 5 minutes' worth of it is already gone
    assert budget.time_left == timedelta(days=3) - timedelta(minutes=5)


def test_the_declared_opening_spend_is_taken_off_the_remaining_budget(window):
    rows = make_rows(window.window.start, [(0, 99, 1)])
    fresh = evaluate(rows, parse_policy(source()), window).error_budget
    used = evaluate(rows, parse_policy(source(opening_budget_spent=0.25)), window).error_budget
    assert used.opening_spent == Fraction(1, 4)
    assert used.spent == fresh.spent
    assert used.remaining == fresh.remaining - Fraction(1, 4)


def test_changing_the_objective_recomputes_the_budget_from_the_same_rows(report_for, policy):
    strict = report_for("corrected/scenario-A", using=policy.with_objective("0.999")).error_budget
    loose = report_for("corrected/scenario-A", using=policy.with_objective("0.99")).error_budget
    assert loose.spent == strict.spent / 10
    assert loose.remaining > strict.remaining
    assert loose.allowed_failures == strict.allowed_failures * 10


def test_no_failures_spend_nothing_and_nothing_runs_out(window):
    rows = make_rows(window.window.start, [(0, 100, 0)])
    budget = evaluate(rows, parse_policy(source()), window).error_budget
    assert budget.spent == 0
    assert budget.remaining == 1
    assert budget.time_left is None
    assert present(budget)["time_left_text"] == "nothing is burning it"


def test_an_objective_of_100_percent_has_no_budget_to_spend(window):
    rows = make_rows(window.window.start, [(0, 99, 1)])
    budget = evaluate(rows, parse_policy(source(objective=1)), window).error_budget
    assert budget.status == "no_budget"
    assert budget.remaining is None and budget.spent is None
    assert "undefined" in present(budget)["remaining_text"]


def test_overspending_is_shown_as_exhausted_not_as_a_negative_time(window):
    rows = make_rows(window.window.start, [(0, 0, 100)])
    budget = evaluate(rows, parse_policy(source(opening_budget_spent=1)), window).error_budget
    assert budget.remaining < 0
    assert budget.exhausted
    assert present(budget)["time_left_text"] == "exhausted"


def test_only_the_telemetry_before_the_decision_time_is_counted(window):
    rows = make_rows(window.window.start, [(s, 99, 1) for s in range(0, 300, 60)])
    half = evaluate(rows, parse_policy(source()), window, as_of=window.window.start + timedelta(minutes=2))
    assert half.error_budget.observed == timedelta(minutes=2)


@pytest.mark.parametrize("value", [-0.1, 1.5, "a quarter", True])
def test_the_opening_spend_must_be_a_share_between_0_and_1(value):
    with pytest.raises(PolicyError):
        parse_policy(source(opening_budget_spent=value))


def test_the_shipped_file_declares_a_fresh_budget(policy):
    assert policy.opening_budget_spent == 0
    assert policy.budget_window == MONTH
