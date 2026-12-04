"""A change is a candidate only when its object belongs to the failing upstream.

The same field, moved the same way, on some other service is not a cause, however
recent it is."""
from datetime import timedelta

import pytest

from adapters.config.mechanisms_file import load_mechanisms
from core.attribution.engine import attribute, relation
from core.attribution.evidence import gather
from core.domain.dataset import ServiceEntry
from core.domain.telemetry import ChangeEvent, MetricSeries
from tests.conftest import ROOT, make_rows
from tests.unit.test_attribution import Bare

FIELD = "trafficPolicy.connectionPool.tcp.maxConnections"
DIRECTORY = ["payments-api", "ledger-service", "kyc-service", "fx-rates-service", "fx-rates-cache"]


class Overflowing(Bare):
    """Requests, a directory, and one counter showing pool overflow towards `upstream`."""

    def __init__(self, rows, info, changes, upstream, directory=DIRECTORY):
        super().__init__(rows, info, changes)
        self.upstream, self.directory = upstream, directory

    def services(self, dataset_id):
        return [ServiceEntry(name, "TEAM", True) for name in self.directory]

    def all_series(self, dataset_id, window):
        cluster = f"outbound|8080||{self.upstream}.payments.svc.cluster.local"
        labels = {"cluster": cluster, "workload": "payments-api"}
        return [MetricSeries("synthetic", "MET-1", "envoy_cluster_upstream_rq_pending_overflow", labels,
                             "window_total", ((self.info.window.end, 20),))]


def cut(change_id, name, sha, at, **extra):
    return ChangeEvent("synthetic", change_id, "git", at, {
        "object_kind": "DestinationRule", "object_name": name, "committed_at": at, "field": FIELD,
        "previous_value": "200", "current_value": "20", "commit_sha": sha, "author": "someone@example",
        "message": "m", **extra,
    })


def run(policy, window, changes, upstream="ledger-service", directory=DIRECTORY):
    source = Overflowing(make_rows(window.window.start, [(0, 80, 20)]), window, changes, upstream, directory)
    table = load_mechanisms(ROOT / "config" / "mechanisms.yaml")
    return attribute(gather(source, source, source, source, policy, "synthetic", table.settings), table)


def test_the_same_field_and_direction_on_an_unrelated_service_is_ruled_out_with_the_reason(policy, window):
    recent = window.window.start - timedelta(minutes=2)
    result = run(policy, window, [cut("CFG-1", "kyc-service", "aaa", recent)])
    assert result.cause is None
    assert result.status == "NEEDS_REVIEW"
    reason = next(r.reason for r in result.ruled_out if r.change_id == "CFG-1")
    assert "DestinationRule/kyc-service does not belong to the failing upstream (ledger-service)" in reason
    assert [m.subjects for m in result.mechanisms] == [("ledger-service",)]


def test_with_one_related_and_one_unrelated_change_there_is_no_tie(policy, window):
    start = window.window.start
    result = run(policy, window, [
        cut("CFG-1", "ledger-service", "aaa", start - timedelta(minutes=40)),
        cut("CFG-2", "kyc-service", "bbb", start - timedelta(minutes=1)),
    ])
    assert result.cause is not None
    assert result.cause.object == "DestinationRule/ledger-service"
    assert [d.change_id for d in result.cause.fields] == ["CFG-1"]
    assert any(r.change_id == "CFG-2" and "does not belong" in r.reason for r in result.ruled_out)


def test_a_near_identical_name_that_is_another_service_in_the_directory_is_not_related(policy, window):
    at = window.window.start - timedelta(minutes=5)
    result = run(policy, window, [cut("CFG-1", "fx-rates-cache", "aaa", at)], upstream="fx-rates-service")
    assert result.cause is None
    assert any(r.change_id == "CFG-1" and "does not belong" in r.reason for r in result.ruled_out)


def test_an_object_that_names_its_host_is_judged_by_the_host_not_by_its_own_name(policy, window):
    at = window.window.start - timedelta(minutes=5)
    named_for_other = run(policy, window, [cut("CFG-1", "ledger-service", "aaa", at, host="kyc-service.payments.svc.cluster.local")])
    assert named_for_other.cause is None
    named_for_upstream = run(policy, window, [cut("CFG-1", "pool-limits", "aaa", at, host="ledger-service.payments.svc.cluster.local")])
    assert named_for_upstream.cause is not None and named_for_upstream.cause.object == "DestinationRule/pool-limits"


def test_when_the_evidence_names_no_upstream_the_filter_is_off_and_that_is_said(policy, window):
    class Unlabelled(Overflowing):
        def all_series(self, dataset_id, window):
            return [MetricSeries("synthetic", "MET-1", "envoy_cluster_upstream_rq_pending_overflow", {},
                                 "window_total", ((self.info.window.end, 20),))]

    at = window.window.start - timedelta(minutes=5)
    source = Unlabelled(make_rows(window.window.start, [(0, 80, 20)]), window, [cut("CFG-1", "anything", "aaa", at)], "x")
    table = load_mechanisms(ROOT / "config" / "mechanisms.yaml")
    result = attribute(gather(source, source, source, source, policy, "synthetic", table.settings), table)
    assert result.cause is not None
    assert any("does not name the failing upstream" in gap for gap in result.gaps)


@pytest.mark.parametrize("name, service, expected", [
    ("ledger-service", "ledger-service", "named"),
    ("ledger-service-canary", "ledger-service", "named"),
    ("LEDGER-SERVICE", "ledger-service", "named"),
    ("ledger-limits", "ledger-service", "by_name"),
    ("ledger.strict-idempotency", "ledger-service", "by_name"),
    ("payments-to-ledger", "ledger-service", "by_name"),
    ("gateway-local-ratelimit", "gateway-edge", "by_name"),
    ("kyc-service", "ledger-service", None),
    ("fx-rates-cache", "fx-rates-service", None),
    ("ledgerbook", "ledger-service", None),
    (None, "ledger-service", None),
])
def test_how_a_name_ties_an_object_to_a_service(name, service, expected):
    assert relation(name, service, DIRECTORY) == expected
