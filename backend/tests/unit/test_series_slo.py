"""The indicator from counters: resets, missing scrapes, and what cannot be applied."""
from datetime import datetime, timedelta
from dataclasses import replace

import pytest

from core.domain.dataset import DatasetInfo
from core.domain.telemetry import MetricSeries, TimeWindow
from core.slo.measure import from_series, latency_from_series
from core.slo.series import activity, increases, rose
from tests.conftest import BST

START = datetime(2026, 12, 1, 0, 0, tzinfo=BST)
MINUTE = timedelta(minutes=1)


def counter(name, labels, values, series_id="S"):
    return MetricSeries("synthetic", series_id, name, labels, "counter", tuple((START + i * MINUTE, v) for i, v in enumerate(values)))


def info(steps):
    return DatasetInfo("synthetic", TimeWindow(START, START + steps * MINUTE))


def edge(ok, bad):
    return [
        counter("istio_requests_total", {"reporter": "destination", "destination_service": "payments-api", "response_code": "200"}, ok, "OK"),
        counter("istio_requests_total", {"reporter": "destination", "destination_service": "payments-api", "response_code": "500"}, bad, "BAD"),
    ]


def test_a_counter_reset_is_counted_from_zero_not_as_a_negative_increase():
    steps = increases(counter("c", {}, [100, 110, 120, 5, 15]))
    assert [s.value for s in steps] == [None, 10, 10, 5, 10]
    assert [s.reset for s in steps] == [False, False, False, True, False]


def test_a_missing_sample_is_no_data_and_the_next_sample_carries_the_increase():
    steps = increases(counter("c", {}, [100, 110, None, None, 140]))
    assert [s.value for s in steps] == [None, 10, None, None, 30]


@pytest.mark.parametrize(("early_errors", "recent_errors", "fires"), [
    (6, 6, True),
    (5, 6, False),
    (7, 5, False),
])
def test_tier_two_fires_only_when_both_covered_windows_reach_six(
    policy, early_errors, recent_errors, fires,
):
    failures = [early_errors] * 330 + [recent_errors] * 30
    ok = [0]
    bad = [0]
    for errors in failures:
        ok.append(ok[-1] + 1_000 - errors)
        bad.append(bad[-1] + errors)
    report = from_series(edge(ok, bad), policy, info(len(failures) + 1))
    assert (2 in report.alert.ticket_tiers) is fires
    assert 2 not in report.alert.page_tiers     # tier 2 records a ticket; only tier 1 pages


def test_a_scrape_gap_is_reported_as_no_data_and_never_as_zero_or_an_error(policy):
    ok = [0, 100, 200, None, None, 500, 600]
    bad = [0, 1, 2, None, None, 5, 6]
    report = from_series(edge(ok, bad), policy, info(7))
    assert report.basis == "series"
    assert report.no_data_steps == 2
    assert report.valid == 606 and report.errors == 6
    assert any("no sample" in note and "never as zero" in note for note in report.notes)


def test_the_covered_policy_requires_samples_and_traffic_in_each_window(policy):
    strict = replace(policy, long_window_history="covered_v1")
    ok = [0] + [999 * step for step in range(1, 361)]
    bad = list(range(361))
    complete = from_series(edge(ok, bad), strict, info(361))
    assert complete.tiers[1].state == "quiet"
    assert complete.tiers[1].long.coverage == complete.tiers[1].short.coverage == 1

    ok[350] = bad[350] = None
    missing = from_series(edge(ok, bad), strict, info(361))
    assert missing.tiers[1].state == "no_data"
    assert missing.tiers[1].long.decisive.status == "insufficient_coverage"
    assert missing.tiers[1].short.decisive.status == "insufficient_coverage"

    sparse = from_series(edge([0] * 360 + [1], [0] * 361), strict, info(361))
    assert sparse.tiers[1].state == "no_data"
    assert sparse.tiers[1].short.decisive.status == "low_traffic"


def test_a_reset_in_the_indicator_series_does_not_lose_or_invent_requests(policy):
    ok = [1000, 1100, 1200, 50, 150]
    bad = [10, 11, 12, 0, 1]
    report = from_series(edge(ok, bad), policy, info(5))
    assert report.counter_resets == 1
    assert report.valid == 100 + 100 + 50 + 100 + 1 + 1 + 0 + 1
    assert report.errors == 3
    assert any("reset" in note for note in report.notes)


def test_a_breakdown_series_is_not_added_to_the_total(policy):
    series = edge([0, 100, 200], [0, 0, 0]) + [
        counter("istio_requests_total", {"reporter": "destination", "destination_service": "payments-api",
                                         "response_code": "200", "pod": "p-1"}, [0, 40, 80], "POD"),
        counter("istio_requests_total", {"reporter": "destination", "destination_service": "payments-api",
                                         "response_code": "503", "route": "/payout"}, [0, 1, 2], "ROUTE"),
    ]
    report = from_series(series, policy, info(3))
    assert report.valid == 200 and report.errors == 0


def test_calls_refused_before_reaching_an_upstream_count_as_failed_requests(policy):
    series = edge([0, 90, 180], [0, 0, 0]) + [
        counter("istio_requests_total", {"reporter": "source", "source_workload": "payments-api",
                                         "destination_service": "ledger-service", "response_code": "503",
                                         "response_flags": "UO"}, [0, 10, 20], "UO"),
        counter("istio_requests_total", {"reporter": "source", "source_workload": "someone-else",
                                         "destination_service": "ledger-service", "response_code": "503",
                                         "response_flags": "UO"}, [0, 50, 100], "OTHER"),
    ]
    report = from_series(series, policy, info(3))
    assert report.valid == 200 and report.errors == 20


def test_exclusions_that_need_a_request_flag_are_reported_as_not_applied(policy):
    report = from_series(edge([0, 100], [0, 1]), policy, info(2))
    for rule in policy.exclusions:
        assert any(rule.id in note and "not applied" in note for note in report.notes)
    assert all(item.removed == 0 for item in report.exclusions)


def test_no_matching_series_gives_an_empty_indicator_with_the_reason(policy):
    report = from_series([counter("something_else", {}, [0, 1])], policy, info(2))
    assert report.valid == 0
    assert all(tier.state == "no_data" for tier in report.tiers)
    assert any("no istio_requests_total series" in note for note in report.notes)


def test_a_steady_trickle_is_not_a_rise_and_a_jump_is():
    steady = counter("c", {}, list(range(0, 200)))
    jump = counter("c", {}, [0] * 150 + [i * 20 for i in range(50)])
    window = (START + 140 * MINUTE, START + 200 * MINUTE)
    assert rose(activity(steady, *window), 10, 3) is False
    assert rose(activity(jump, *window), 10, 3) is True


def test_a_handful_of_events_is_below_the_minimum():
    few = counter("c", {}, [0] * 190 + [1] * 10)
    assert rose(activity(few, START + 140 * MINUTE, START + 200 * MINUTE), 10, 3) is False


def buckets(fast, total):
    labels = {"reporter": "destination", "destination_service": "payments-api", "route": "/charge"}
    return [
        counter("istio_request_duration_milliseconds_bucket", {**labels, "le": "300"}, fast, "FAST"),
        counter("istio_request_duration_milliseconds_bucket", {**labels, "le": "+Inf"}, total, "ALL"),
    ]


def test_the_slow_share_is_never_negative_and_the_inconsistency_is_flagged(policy):
    fast = [0, 100, 205, 300]      # in the second step the bucket overtakes the total
    total = [0, 100, 200, 300]
    report = latency_from_series(buckets(fast, total), policy, info(4))
    assert report.slow == 0
    assert report.slow_share >= 0
    assert any("inconsistent histogram" in note for note in report.notes)


def test_the_latency_report_says_what_the_histogram_covers(policy):
    report = latency_from_series(buckets([0, 50, 100], [0, 100, 200]), policy, info(3))
    assert report.measured_on == ("route=/charge",)
    assert report.slow == 100 and report.requests == 200
    assert report.alert.route == "ticket"


def test_no_histogram_means_no_latency_report(policy):
    assert latency_from_series(edge([0, 1], [0, 0]), policy, info(2)) is None


@pytest.mark.parametrize("section", ["series_indicator", "latency"])
def test_unknown_keys_in_the_series_sections_are_rejected(section):
    import yaml

    from core.slo.policy import PolicyError, parse_policy
    from tests.conftest import ROOT

    data = yaml.safe_load((ROOT / "config" / "slo.yaml").read_text(encoding="utf-8"))
    data[section]["surprise"] = 1
    with pytest.raises(PolicyError):
        parse_policy(data)
