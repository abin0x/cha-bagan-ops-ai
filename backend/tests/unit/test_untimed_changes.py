"""A change record that does not say when it happened.

It must load, be marked as having no time, and count as unordered evidence: it can be
shown and asked about, but nothing may be concluded from its position on the timeline.
"""
import json
import shutil
from datetime import timedelta

import pytest

from adapters.config.mechanisms_file import load_mechanisms
from adapters.fixtures.part1 import SUFFIX, Part1Fixtures
from core.attribution.engine import attribute
from core.attribution.evidence import gather
from core.domain.telemetry import TimeWindow
from core.usecases.diagnose import diagnose
from tests.conftest import FIXTURES, ROOT

TIMES = ("committed_at", "merged_at", "synced_at")


@pytest.fixture(scope="module")
def table():
    return load_mechanisms(ROOT / "config" / "mechanisms.yaml")


def edited(tmp_path, shipped, edit):
    """A copy of one shipped file with `edit` applied to its parsed content."""
    source = FIXTURES / "corrected" / f"{shipped}{SUFFIX}"
    target = tmp_path / f"{shipped}{SUFFIX}"
    shutil.copy(source, target)
    document = json.loads(target.read_text(encoding="utf-8"))
    edit(document)
    target.write_text(json.dumps(document), encoding="utf-8")
    return Part1Fixtures(tmp_path), f"original/{shipped}"


def everything(reader, dataset_id):
    info = reader.describe(dataset_id)
    return reader.changes(dataset_id, TimeWindow(info.window.start - timedelta(days=30), info.window.end + timedelta(seconds=1)))


def cause_ids(policy, table, shipped="scenario-A"):
    reader = Part1Fixtures(FIXTURES)
    result = attribute(gather(reader, reader, reader, reader, policy, f"corrected/{shipped}", table.settings), table)
    assert result.status == "ATTRIBUTED"
    return {delta.change_id for delta in result.cause.fields}


def strip(ids, keep=()):
    def edit(document):
        for revision in document["config_revisions"]:
            if revision["id"] in ids:
                for key in TIMES:
                    if key not in keep:
                        revision.pop(key, None)
    return edit


def run(reader, dataset_id, policy, table):
    return attribute(gather(reader, reader, reader, reader, policy, dataset_id, table.settings), table)


# --- loading --------------------------------------------------------------------------

def test_a_revision_with_no_time_at_all_loads_and_is_marked(tmp_path, policy, table):
    ids = cause_ids(policy, table)
    reader, dataset_id = edited(tmp_path, "scenario-A", strip(ids))
    changes = everything(reader, dataset_id)
    untimed = [c for c in changes if c.id in ids]
    assert untimed and all(c.at is None and c.attributes["time_known"] is False for c in untimed)
    timed = [c for c in changes if c.at is not None]
    assert changes == timed + [c for c in changes if c.at is None], "records without a time come last"
    assert timed == sorted(timed, key=lambda c: c.at)


def test_a_revision_with_only_a_merge_time_has_no_place_on_the_timeline(tmp_path, policy, table):
    ids = cause_ids(policy, table)
    reader, dataset_id = edited(tmp_path, "scenario-A", strip(ids, keep=("merged_at",)))
    for change in everything(reader, dataset_id):
        if change.id in ids:
            assert change.at is None and change.attributes["time_known"] is False
            assert change.attributes["merged_at"].utcoffset() is not None, "what is recorded is kept"


def test_a_revision_with_only_a_sync_time_is_placed_at_its_sync(tmp_path, policy, table):
    """Age is measured from the sync when there is one, so a sync time alone is a time."""
    ids = cause_ids(policy, table)
    reader, dataset_id = edited(tmp_path, "scenario-A", strip(ids, keep=("synced_at",)))
    for change in everything(reader, dataset_id):
        if change.id in ids:
            assert change.at == change.attributes["synced_at"]
            assert "committed_at" not in change.attributes
            assert change.attributes.get("time_known", True) is True


@pytest.mark.parametrize("bad", ["yesterday", "2026-12-03T01:55:00", 20261203, ""])
def test_a_time_that_cannot_be_read_counts_as_not_recorded(tmp_path, policy, table, bad):
    ids = cause_ids(policy, table)

    def edit(document):
        for revision in document["config_revisions"]:
            if revision["id"] in ids:
                for key in TIMES:
                    revision.pop(key, None)
                revision["committed_at"] = bad

    reader, dataset_id = edited(tmp_path, "scenario-A", edit)
    for change in everything(reader, dataset_id):
        if change.id in ids:
            assert change.at is None and change.attributes["time_known"] is False


def test_a_recorded_platform_action_without_a_time_loads_and_is_marked(tmp_path):
    def edit(document):
        document["context"]["remediation_attempt"].pop("at")

    reader, dataset_id = edited(tmp_path, "scenario-H", edit)
    actions = [c for c in everything(reader, dataset_id) if c.source == "platform_action"]
    assert len(actions) == 1
    assert actions[0].at is None and actions[0].attributes["time_known"] is False


# --- attribution ----------------------------------------------------------------------

@pytest.mark.parametrize("keep", [(), ("merged_at",)])
def test_an_untimed_change_is_never_named_as_the_cause_on_its_own(tmp_path, policy, table, keep):
    ids = cause_ids(policy, table)
    reader, dataset_id = edited(tmp_path, "scenario-A", strip(ids, keep=keep))
    result = run(reader, dataset_id, policy, table)
    assert result.status == "NEEDS_REVIEW"
    assert result.cause is None
    assert result.confidence != "established"
    assert any("no time" in gap for gap in result.gaps)
    assert result.question and "When did" in result.question, "the operator is asked when the change was made"
    assert result.mechanism_confidence == "established", "what is failing is still known"
    assert result.rollback_target is None, "no rollback is proposed for a change that cannot be ordered"
    assert {c.change_id for c in result.candidates} >= ids, "it is still shown as a candidate"


def test_an_untimed_change_does_not_supersede_a_timed_one(tmp_path, policy, table):
    """With the time of an unrelated-direction revision removed, the dated cause stands."""
    ids = cause_ids(policy, table)

    def edit(document):
        for revision in document["config_revisions"]:
            if revision["id"] not in ids:
                for key in TIMES:
                    revision.pop(key, None)

    reader, dataset_id = edited(tmp_path, "scenario-A", edit)
    result = run(reader, dataset_id, policy, table)
    assert result.status == "ATTRIBUTED"
    assert {delta.change_id for delta in result.cause.fields} == ids


def test_a_sync_time_alone_is_enough_to_order_the_change(tmp_path, policy, table):
    ids = cause_ids(policy, table)
    reader, dataset_id = edited(tmp_path, "scenario-A", strip(ids, keep=("synced_at",)))
    result = run(reader, dataset_id, policy, table)
    assert result.status == "ATTRIBUTED"
    assert {delta.change_id for delta in result.cause.fields} == ids


def test_an_earlier_platform_action_without_a_time_is_recognised_and_not_repeated(tmp_path, policy, table):
    def edit(document):
        document["context"]["remediation_attempt"].pop("at")

    reader, dataset_id = edited(tmp_path, "scenario-H", edit)
    result = run(reader, dataset_id, policy, table)
    prior = result.prior_remediation
    assert prior is not None and prior.at is None
    assert prior.outcome == "unknown"
    assert result.repeat_allowed is False
    assert any("carries no time" in gap for gap in result.gaps)
    assert result.cause is None or result.cause.kind != "platform_action", \
        "without a time the action cannot be shown to have made things worse"


def test_the_whole_diagnosis_runs_on_untimed_records(tmp_path, policy, table):
    ids = cause_ids(policy, table)
    reader, dataset_id = edited(tmp_path, "scenario-A", strip(ids))
    diagnosis = diagnose(reader, reader, reader, reader, _Fixed(reader, dataset_id), policy, table, dataset_id,
                         timedelta(minutes=5))
    assert diagnosis.attribution.status == "NEEDS_REVIEW"


class _Fixed:
    """A clock that reads the dataset's own decision time."""

    def __init__(self, reader, dataset_id):
        self._now = reader.describe(dataset_id).decision_time

    def now(self):
        return self._now
