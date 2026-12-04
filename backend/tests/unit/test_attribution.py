"""Attribution by mechanism, not by recency. The cases a naive system gets wrong."""
from datetime import timedelta

import pytest

from adapters.config.mechanisms_file import load_mechanisms
from core.attribution.engine import attribute
from core.attribution.evidence import gather
from core.domain.dataset import DatasetInfo
from core.domain.telemetry import TimeWindow
from core.slo.engine import evaluate
from tests.conftest import BST, ROOT, make_rows


@pytest.fixture(scope="module")
def mechanisms():
    return load_mechanisms(ROOT / "config" / "mechanisms.yaml")


@pytest.fixture(scope="module")
def attribution_for(fixtures, policy, mechanisms):
    def run(dataset_id):
        return attribute(gather(fixtures, fixtures, fixtures, fixtures, policy, dataset_id), mechanisms)

    return run


def ids(items):
    return {item.change_id for item in items}


# --- A: the decoy older revision ------------------------------------------------------

@pytest.mark.parametrize("dataset_id", ["original/scenario-A", "corrected/scenario-A"])
def test_a_cause_is_the_recent_pool_cut_and_the_older_revision_is_ruled_out(attribution_for, dataset_id):
    result = attribution_for(dataset_id)
    assert result.status == "ATTRIBUTED"
    assert result.cause.kind == "configuration"
    assert result.cause.object == "DestinationRule/ledger-service"
    deltas = {(d.field.rsplit(".", 1)[-1], d.previous_value, d.current_value) for d in result.cause.fields}
    assert ("maxConnections", "200", "20") in deltas
    ruled = {r.change_id: r.reason for r in result.ruled_out}
    older = [c for c in ruled if c not in ids(result.cause.fields)]
    assert older, "the older revision on the same object is listed as ruled out"
    assert all("superseded" in ruled[c] or "direction" in ruled[c] for c in older)


def test_a_corrected_names_both_fields_of_the_one_commit(attribution_for):
    result = attribution_for("corrected/scenario-A")
    assert len(result.cause.fields) == 2
    assert len({d.commit_sha for d in result.cause.fields}) == 1
    assert any("http1MaxPendingRequests" in d.field for d in result.cause.fields)


def test_a_is_supported_by_metric_log_and_trace(attribution_for):
    result = attribution_for("corrected/scenario-A")
    assert {ref.kind for ref in result.evidence} >= {"metric", "log", "trace"}
    assert result.confidence == "established"
    assert all(ref.dataset_id == "corrected/scenario-A" for ref in result.evidence)


# --- D: the only config change is an amplifier ---------------------------------------

def test_d_the_retry_change_is_an_amplifier_not_the_cause(attribution_for):
    result = attribution_for("corrected/scenario-D")
    assert result.cause.kind == "dependency"
    assert result.cause.object == "ledger-service"
    assert result.cause.fields == ()
    assert len(result.amplifiers) == 1
    assert "retries" in result.amplifiers[0].field
    assert result.amplifiers[0].change_id not in ids(result.cause.fields)


def test_d_says_that_no_change_explains_the_upstream_errors(attribution_for):
    result = attribution_for("corrected/scenario-D")
    assert any("no change" in gap for gap in result.gaps)


# --- E: no config change at all -------------------------------------------------------

def test_e_names_the_pod_and_not_the_service(attribution_for, fixtures):
    result = attribution_for("corrected/scenario-E")
    assert result.cause.kind == "workload"
    pods = [p for group in fixtures.environment("corrected/scenario-E")["pods"].values() for p in group]
    assert result.cause.object in pods
    assert result.cause.fields == ()
    assert result.blast_radius.affected == 1
    assert result.blast_radius.total == len(pods)


def test_e_records_the_log_without_a_trace_id_as_a_gap(attribution_for):
    result = attribution_for("corrected/scenario-E")
    assert any("trace id" in gap for gap in result.gaps)


# --- H: the telemetry already holds a failed remediation ------------------------------

def test_h_recognises_the_earlier_action_and_that_it_made_things_worse(attribution_for):
    result = attribution_for("corrected/scenario-H")
    prior = result.prior_remediation
    assert prior is not None
    assert prior.outcome == "worse"
    assert prior.error_rate_after > prior.error_rate_before
    assert result.cause.kind == "platform_action"
    assert result.repeat_allowed is False


def test_h_the_rollback_target_is_invalid(attribution_for):
    result = attribution_for("corrected/scenario-H")
    assert result.rollback_target is not None
    assert result.rollback_target.valid is False
    assert result.rollback_target.reasons


def test_a_rollback_target_is_valid_where_the_previous_value_worked(attribution_for):
    result = attribution_for("corrected/scenario-A")
    assert result.prior_remediation is None
    assert result.rollback_target.valid is True
    assert result.repeat_allowed is True


# --- C and B --------------------------------------------------------------------------

def test_c_attributes_shedding_to_the_limiter_change(attribution_for):
    result = attribution_for("corrected/scenario-C")
    assert result.cause.kind == "configuration"
    assert result.cause.object.startswith("EnvoyFilter/")


def test_b_attributes_to_the_canary_route_not_to_the_service(attribution_for):
    result = attribution_for("corrected/scenario-B")
    assert result.cause.kind == "configuration"
    assert "canary" in result.cause.object
    assert result.cause.scope == "canary"


# --- declining ------------------------------------------------------------------------

class Bare:
    """A telemetry source with requests and nothing else."""

    def __init__(self, rows, info, changes=()):
        self.rows, self.info, self._changes = rows, info, list(changes)

    def describe(self, dataset_id):
        return self.info

    def requests(self, dataset_id, window):
        return self.rows

    def services(self, dataset_id):
        return []

    def all_series(self, dataset_id, window):
        return []

    def logs(self, dataset_id, window, service=None, trace_id=None):
        return []

    def spans(self, dataset_id, window, trace_id=None):
        return []

    def changes(self, dataset_id, window):
        return self._changes

    def sources_searched(self, dataset_id):
        return ["git"]

    def environment(self, dataset_id):
        return {}


def test_errors_with_no_mechanism_signal_are_not_attributed(policy, mechanisms, window):
    source = Bare(make_rows(window.window.start, [(0, 80, 20)]), window)
    result = attribute(gather(source, source, source, source, policy, "synthetic"), mechanisms)
    assert result.status == "UNATTRIBUTED"
    assert result.cause is None
    assert result.confidence == "unknown"
    assert result.gaps
    assert result.question


def test_a_recent_change_alone_is_not_a_cause(policy, mechanisms, window):
    from core.domain.telemetry import ChangeEvent

    at = window.window.start - timedelta(minutes=3)
    change = ChangeEvent("synthetic", "CFG-X", "git", at, {
        "object_kind": "DestinationRule", "object_name": "anything", "committed_at": at,
        "field": "trafficPolicy.connectionPool.tcp.maxConnections", "previous_value": "200", "current_value": "20",
        "commit_sha": "abc", "author": "someone@example", "message": "m",
    })
    source = Bare(make_rows(window.window.start, [(0, 80, 20)]), window, [change])
    result = attribute(gather(source, source, source, source, policy, "synthetic"), mechanisms)
    assert result.status == "UNATTRIBUTED"
    assert result.cause is None


def test_no_errors_means_nothing_to_attribute(policy, mechanisms, window):
    source = Bare(make_rows(window.window.start, [(0, 100, 0)]), window)
    result = attribute(gather(source, source, source, source, policy, "synthetic"), mechanisms)
    assert result.status == "NO_FAILURE"
    assert result.cause is None


def test_no_result_ever_carries_a_probability(attribution_for, fixtures):
    for dataset_id in fixtures.datasets():
        result = attribution_for(dataset_id)
        assert result.confidence in ("established", "probable", "possible", "unknown")
        assert result.mechanism_confidence in ("established", "probable", "possible", "unknown")
        assert result.status in ("ATTRIBUTED", "NEEDS_REVIEW", "UNATTRIBUTED", "NO_FAILURE", "WITHIN_OBJECTIVE")
