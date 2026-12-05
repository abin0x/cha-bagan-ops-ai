"""The cases a naive indicator gets wrong, checked against the shipped telemetry.

The numbers asserted here are properties of the fixture files. The engine itself knows
none of them: tests/unit/test_no_answer_keys.py and the regenerated-seed test check that.
"""
from dataclasses import replace
from fractions import Fraction

import pytest

from core.slo.engine import evaluate
from core.slo.policy import PolicyError, parse_policy
from tests.conftest import make_rows


def rule(report, rule_id):
    return next(r for r in report.exclusions if r.rule_id == rule_id)


def tier(report, number):
    return next(t for t in report.tiers if t.tier == number)


# --- H: the telemetry already contains a failed remediation -------------------------

def test_h_error_rate_steps_up_part_way_through_the_window(report_for):
    report = report_for("original/scenario-H")
    assert (report.errors, report.valid) == (19704, 30000)
    rates = [bucket.error_rate for bucket in report.timeline]
    assert len(rates) == 5
    assert all(rate < Fraction(1, 5) for rate in rates[:2])
    assert all(rate == 1 for rate in rates[2:])


def test_h_evaluated_before_the_step_shows_the_earlier_rate(report_for, fixtures):
    info = fixtures.describe("original/scenario-H")
    early = report_for("original/scenario-H", as_of=info.window.start.replace(minute=2))
    assert early.valid == 12000
    assert early.errors == 825 + 879
    assert early.decision_time == info.window.start.replace(minute=2)


# --- D: retries amplify; the budget is charged on what users saw ---------------------

def test_d_user_visible_rate_excludes_retried_attempts(report_for):
    report = report_for("original/scenario-D")
    assert report.total_rows == 32400
    assert report.raw_errors == 3600
    assert (report.errors, report.valid) == (1200, 30000)
    assert report.error_rate == Fraction(4, 100)
    assert report.burn.value == 40
    retried = rule(report, "retried-attempt")
    assert retried.removed == 2400
    assert retried.removed_errors == 2400


def test_d_rate_without_the_retry_rule_is_the_internal_rate(report_for):
    retried = rule(report_for("original/scenario-D"), "retried-attempt")
    assert (retried.errors_without, retried.valid_without) == (3600, 32400)
    assert round(float(retried.error_rate_without), 3) == 0.111


# --- C: shed requests are excluded and counted; a residual remains -------------------

def test_c_shed_requests_are_excluded_and_counted(report_for):
    report = report_for("original/scenario-C")
    assert report.raw_errors == 9105
    shed = rule(report, "mesh-local-rate-limit")
    assert shed.removed == 9000
    assert (report.errors, report.valid) == (105, 21000)
    assert report.error_rate == Fraction(5, 1000)
    assert report.burn.value == 5


def test_c_rate_without_the_shed_rule(report_for):
    shed = rule(report_for("original/scenario-C"), "mesh-local-rate-limit")
    assert (shed.errors_without, shed.valid_without) == (9105, 30000)
    assert shed.burn_without.value == Fraction(9105, 30000) / Fraction(1, 1000)


def test_c_residual_burn_fires_the_slow_tiers_only(report_for):
    report = report_for("original/scenario-C")
    assert [t.tier for t in report.tiers if t.state == "firing"] == [3, 4]


# --- B: both readings ----------------------------------------------------------------

def test_b_original_reading_is_seven_times_burn(report_for):
    report = report_for("original/scenario-B")
    assert report.raw_errors == 4261
    assert rule(report, "canary-route").removed == 4080
    assert (report.errors, report.valid) == (181, 25920)
    assert round(float(report.burn.value), 1) == 7.0
    assert tier(report, 1).state == "quiet"


def test_b_corrected_reading_is_under_one(report_for):
    report = report_for("corrected/scenario-B")
    assert report.raw_errors == 4260
    assert rule(report, "canary-route").removed == 4242
    assert (report.errors, report.valid) == (18, 25758)
    assert round(float(report.burn.value), 1) == 0.7
    assert [t.state for t in report.tiers] == ["quiet"] * 4


def test_b_without_the_canary_rule_looks_like_a_full_outage(report_for):
    canary = rule(report_for("corrected/scenario-B"), "canary-route")
    assert (canary.errors_without, canary.valid_without) == (4260, 30000)
    assert canary.burn_without.value == 142


def test_a_and_b_differ_only_through_the_canary_flag(report_for):
    a, b = report_for("corrected/scenario-A"), report_for("corrected/scenario-B")
    assert a.raw_errors == b.raw_errors
    assert a.burn.value == 142 and b.burn.value < 1


# --- the objective lives in configuration -------------------------------------------

def test_at_99_9_the_fast_tier_fires(report_for):
    report = report_for("original/scenario-A")
    assert report.burn.value == 142
    assert tier(report, 1).state == "firing"


def test_at_99_the_same_data_is_just_under_the_fast_tier(report_for, policy):
    report = report_for("original/scenario-A", using=policy.with_objective("0.99"))
    assert report.burn.value == Fraction(142, 10)
    assert tier(report, 1).state == "quiet"
    assert tier(report, 1).factor == Fraction(144, 10)
    assert tier(report, 2).state == "firing"


def test_objective_of_100_percent_is_undefined_not_a_crash(report_for, policy):
    report = report_for("original/scenario-A", using=policy.with_objective("1"))
    assert report.burn.value is None
    assert report.burn.status == "no_budget"
    assert report.errors == 4260
    assert all(t.state == "undefined" for t in report.tiers)
    assert all(r.burn_without.value is None for r in report.exclusions)


@pytest.mark.parametrize("bad", ["0", "-0.5", "1.01", "99.9", "high", None])
def test_impossible_objectives_are_rejected(policy, bad):
    with pytest.raises(PolicyError):
        policy.with_objective(bad)


# --- an empty window -----------------------------------------------------------------

def test_no_requests_gives_no_rate_and_no_division(policy, window):
    report = evaluate([], policy, window)
    assert (report.valid, report.errors, report.total_rows) == (0, 0, 0)
    assert report.error_rate is None
    assert report.burn.value is None
    assert report.burn.status == "no_requests"
    assert all(t.state == "no_data" for t in report.tiers)


def test_every_request_excluded_is_also_an_empty_indicator(policy, window):
    rows = make_rows(window.window.start, [(0, 5, 5)], is_canary=True)
    report = evaluate(rows, policy, window)
    assert report.total_rows == 10
    assert report.valid == 0
    assert report.burn.status == "no_requests"
    assert rule(report, "canary-route").removed == 10


def test_empty_window_with_a_100_percent_objective(policy, window):
    report = evaluate([], policy.with_objective("1"), window)
    assert report.burn.value is None
    assert report.burn.status == "no_requests"


# --- exclusions ----------------------------------------------------------------------

def test_each_rule_reports_what_it_removed_and_the_rate_without_it(policy, window):
    start = window.window.start
    rows = (
        make_rows(start, [(0, 90, 10)])
        + make_rows(start, [(1, 0, 20)], is_canary=True)
        + make_rows(start, [(2, 0, 30)], mesh_rejected=True)
        + make_rows(start, [(3, 5, 15)], attempt_number=2)
    )
    report = evaluate(rows, policy, window)
    assert (report.errors, report.valid) == (10, 100)
    assert report.excluded == 70
    expect = {
        "canary-route": (20, Fraction(30, 120)),
        "mesh-local-rate-limit": (30, Fraction(40, 130)),
        "retried-attempt": (20, Fraction(25, 120)),
    }
    for rule_id, (removed, rate_without) in expect.items():
        found = rule(report, rule_id)
        assert found.removed == removed
        assert found.error_rate_without == rate_without


def test_a_row_matching_two_rules_is_removed_once(policy, window):
    rows = make_rows(window.window.start, [(0, 0, 4)], is_canary=True, mesh_rejected=True)
    rows += make_rows(window.window.start, [(0, 10, 0)])
    report = evaluate(rows, policy, window)
    assert report.excluded == 4
    assert rule(report, "canary-route").removed == 4
    assert rule(report, "canary-route").removed_only_by_this == 0
    assert rule(report, "canary-route").errors_without == 0  # the other rule still removes them


def test_a_disabled_rule_removes_nothing_but_still_shows_its_matches(policy, window):
    rules = tuple(replace(r, enabled=(r.id != "canary-route")) for r in policy.exclusions)
    rows = make_rows(window.window.start, [(0, 0, 4)], is_canary=True) + make_rows(window.window.start, [(0, 6, 0)])
    report = evaluate(rows, replace(policy, exclusions=rules), window)
    assert report.valid == 10
    canary = rule(report, "canary-route")
    assert canary.enabled is False
    assert canary.matched == 4
    assert canary.removed == 0


def test_identical_rows_in_one_second_are_all_counted(policy, window):
    rows = make_rows(window.window.start, [(7, 100, 0)])
    assert len({(r.timestamp, r.route, r.outcome) for r in rows}) == 1
    assert evaluate(rows, policy, window).valid == 100


# --- the ladder ----------------------------------------------------------------------

def test_a_tier_exactly_on_its_factor_fires_with_greater_or_equal(policy, window):
    rows = make_rows(window.window.start, [(0, 994, 6)])  # 0.6% of 1000: exactly 6.0x at 99.9%
    report = evaluate(rows, policy, window)
    assert report.burn.value == 6
    assert tier(report, 2).state == "firing"
    strict = evaluate(rows, replace(policy, comparison=">"), window)
    assert tier(strict, 2).state == "quiet"
    assert tier(strict, 3).state == "firing"


def test_long_window_under_the_clean_history_reading(report_for, policy):
    """Five minutes of data inside a one-hour window: if the unseen 55 minutes are taken
    as clean, the one-hour burn is a twelfth of the observed one."""
    report = report_for("original/scenario-A", using=replace(policy, long_window_history="clean_prior"))
    first = tier(report, 1)
    assert first.long.coverage == Fraction(1, 12)
    assert round(float(first.long.burn_clean_prior), 1) == 11.8
    assert first.long.burn_observed == 142
    assert first.state == "quiet"
    assert first.short.decisive.value == 142


def test_both_readings_of_the_long_window_are_always_reported(report_for):
    first = tier(report_for("original/scenario-A"), 1)
    assert first.long.burn_observed == 142
    assert round(float(first.long.burn_clean_prior), 1) == 11.8
    assert first.long.decisive.value == 142  # the shipped policy decides on observed data


def test_policy_rejects_unknown_keys_and_bad_ladders():
    base = {
        "services": {"s": {"edge_path": True, "measured_at": "edge", "objective": 0.999, "window_days": 30}},
        "exclusions": [],
        "burn_rate_ladder": [{"tier": 1, "long": "1h", "short": "5m", "factor": 14.4, "action": "page"}],
    }
    assert parse_policy(base).objective == Fraction(999, 1000)
    with pytest.raises(PolicyError):
        parse_policy({**base, "surprise": 1})
    with pytest.raises(PolicyError):
        parse_policy({**base, "burn_rate_ladder": [{"tier": 1, "long": "5m", "short": "1h", "factor": 1, "action": "page"}]})
    with pytest.raises(PolicyError):
        parse_policy({**base, "tier_comparison": "~"})
    with pytest.raises(PolicyError):
        parse_policy({**base, "exclusions": [{"id": "x", "enabled": True, "match": {"no_such_field": True}}]})


# --- which firing tier pages, and which only opens a ticket --------------------------

def with_actions(policy, actions):
    return replace(policy, tiers=tuple(replace(t, action=actions.get(t.tier, t.action)) for t in policy.tiers))


def test_shipped_policy_pages_on_tier_one_only(policy):
    assert {t.tier: t.action for t in policy.tiers} == {1: "page", 2: "ticket", 3: "ticket", 4: "ticket"}


@pytest.mark.parametrize("group", ["original", "corrected"])
def test_a_at_99_9_pages_through_tier_one(report_for, policy, group):
    alert = report_for(f"{group}/scenario-A", using=policy.with_objective("0.999")).alert
    assert alert.route == "page"
    assert alert.page_tiers == (1,)
    assert alert.ticket_tiers == (2, 3, 4)


@pytest.mark.parametrize("group", ["original", "corrected"])
def test_a_at_99_is_under_tier_one_and_only_opens_a_ticket(report_for, policy, group):
    alert = report_for(f"{group}/scenario-A", using=policy.with_objective("0.99")).alert
    assert alert.route == "ticket"
    assert alert.page_tiers == ()
    assert alert.ticket_tiers == (2, 3, 4)


def test_b_original_burns_below_the_page_threshold_and_only_opens_a_ticket(report_for):
    alert = report_for("original/scenario-B").alert
    assert alert.route == "ticket"
    assert alert.page_tiers == ()
    assert alert.ticket_tiers == (2, 3, 4)


def test_tier_two_pages_again_when_the_file_says_so(report_for, policy):
    paging = with_actions(policy, {2: "page"})
    assert report_for("original/scenario-B", using=paging).alert.route == "page"


def test_b_corrected_raises_nothing(report_for):
    alert = report_for("corrected/scenario-B").alert
    assert alert.route == "none"
    assert alert.page_tiers == alert.ticket_tiers == ()


def test_the_action_of_a_tier_is_configuration(report_for, policy):
    ticket_only = with_actions(policy, {1: "ticket", 2: "ticket"})
    assert report_for("original/scenario-A", using=ticket_only).alert.route == "ticket"


def test_unknown_tier_action_is_rejected():
    base = {
        "services": {"s": {"edge_path": True, "measured_at": "edge", "objective": 0.999, "window_days": 30}},
        "burn_rate_ladder": [{"tier": 1, "long": "1h", "short": "5m", "factor": 14.4, "action": "shout"}],
    }
    with pytest.raises(PolicyError):
        parse_policy(base)


def test_undefined_burn_raises_no_alert_but_says_so(report_for, policy):
    alert = report_for("original/scenario-A", using=policy.with_objective("1")).alert
    assert alert.route == "none"
    assert alert.undecided_tiers == (1, 2, 3, 4)
