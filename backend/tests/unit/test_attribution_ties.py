"""Two changes that both fit the mechanism: the platform asks, it does not pick one."""
from datetime import timedelta

from adapters.config.mechanisms_file import load_mechanisms
from core.attribution.engine import attribute
from core.attribution.evidence import gather
from core.domain.telemetry import ChangeEvent, MetricSeries
from tests.conftest import ROOT, make_rows
from tests.unit.test_attribution import Bare

FIELD = "trafficPolicy.connectionPool.tcp.maxConnections"


class WithOverflow(Bare):
    """Requests plus one metric that shows connection-pool overflow."""

    def all_series(self, dataset_id, window):
        end = self.info.window.end
        return [MetricSeries("synthetic", "MET-1", "envoy_cluster_upstream_rq_pending_overflow", {}, "window_total", ((end, 20),))]


def cut(change_id, name, sha, at):
    return ChangeEvent("synthetic", change_id, "git", at, {
        "object_kind": "DestinationRule", "object_name": name, "committed_at": at, "field": FIELD,
        "previous_value": "200", "current_value": "20", "commit_sha": sha, "author": "someone@example", "message": "m",
    })


def run(policy, window, changes):
    source = WithOverflow(make_rows(window.window.start, [(0, 80, 20)]), window, changes)
    table = load_mechanisms(ROOT / "config" / "mechanisms.yaml")
    return attribute(gather(source, source, source, source, policy, "synthetic"), table)


def test_two_fitting_changes_give_needs_review_with_one_question(policy, window):
    start = window.window.start
    result = run(policy, window, [
        cut("CFG-1", "first", "aaa", start - timedelta(minutes=10)),
        cut("CFG-2", "second", "bbb", start - timedelta(minutes=9)),
    ])
    assert result.status == "NEEDS_REVIEW"
    assert result.cause is None
    assert result.confidence == "unknown"
    assert result.question and result.question.endswith("?")
    assert any("more than one change" in gap for gap in result.gaps)
    assert [m.id for m in result.mechanisms] == ["connection_pool_overflow"]


def test_the_later_of_the_two_is_not_preferred(policy, window):
    start = window.window.start
    early_first = run(policy, window, [
        cut("CFG-1", "first", "aaa", start - timedelta(minutes=10)),
        cut("CFG-2", "second", "bbb", start - timedelta(minutes=1)),
    ])
    assert early_first.cause is None


def test_one_fitting_change_with_one_kind_of_evidence_is_still_only_possible(policy, window):
    result = run(policy, window, [cut("CFG-1", "first", "aaa", window.window.start - timedelta(minutes=10))])
    assert result.cause is not None and result.cause.object == "DestinationRule/first"
    assert result.confidence == "possible"
    assert result.status == "NEEDS_REVIEW"
