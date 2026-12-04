"""Retries: three different numbers that are easy to confuse, each reported on its own."""
from fractions import Fraction

from core.slo.amplification import amplification
from tests.conftest import make_rows


def measure(fixtures, dataset_id):
    info = fixtures.describe(dataset_id)
    return amplification(fixtures.requests(dataset_id, info.window))


def test_d_three_numbers_are_separate(fixtures):
    result = measure(fixtures, "original/scenario-D")
    assert round(float(result.failed_attempt_rate), 3) == 0.111
    assert result.attempts_per_failed_request == 3
    assert result.load_amplification == Fraction(108, 100)


def test_d_shows_the_counters_each_number_came_from(fixtures):
    result = measure(fixtures, "original/scenario-D")
    assert (result.attempts, result.failed_attempts) == (32400, 3600)
    assert (result.first_attempts, result.failed_first_attempts, result.retries) == (30000, 1200, 2400)
    assert result.failed_attempt_rate == Fraction(result.failed_attempts, result.attempts)
    assert result.load_amplification == Fraction(result.attempts, result.first_attempts)


def test_d_agrees_with_the_retry_counters_in_the_metrics(fixtures):
    dataset_id = "original/scenario-D"
    info = fixtures.describe(dataset_id)
    result = measure(fixtures, dataset_id)
    totals = {s.name: s.points[-1][1] for s in fixtures.all_series(dataset_id, info.window)}
    assert result.retries in totals.values()
    assert result.attempts in totals.values()


def test_without_retries_nothing_is_amplified(fixtures):
    result = measure(fixtures, "original/scenario-A")
    assert result.retries == 0
    assert result.load_amplification == 1
    assert result.attempts_per_failed_request == 1


def test_no_requests_gives_no_numbers(window):
    result = amplification([])
    assert result.failed_attempt_rate is None
    assert result.attempts_per_failed_request is None
    assert result.load_amplification is None


def test_no_failures_leaves_attempts_per_failed_request_undefined(window):
    result = amplification(make_rows(window.window.start, [(0, 10, 0)]))
    assert result.failed_attempt_rate == 0
    assert result.attempts_per_failed_request is None
    assert result.load_amplification == 1
