"""The fixture directory can change while the platform runs.

A file that is added, rewritten or removed is seen on the next look at the directory;
nothing parsed from an earlier version of a file is served after the file has changed.
"""
import json
import os
import shutil

import pytest

from adapters.fixtures.catalog import FixtureCatalog
from adapters.fixtures.part1 import SUFFIX, Part1Fixtures, UnknownDataset, UnreadableDataset
from adapters.fixtures.part2 import Part2Fixtures
from tests.conftest import FIXTURES


def shipped_rows():
    return sorted((FIXTURES / "corrected").glob(f"*{SUFFIX}"))


def shipped_series():
    return sorted(p for p in (FIXTURES / "advanced").glob("*.json") if '"step_seconds"' in p.read_text(encoding="utf-8")[:600])


def put(source, target):
    """Write `source` over `target` and make sure the file reads as changed even when the
    two writes land inside one tick of the file system's clock."""
    previous = target.stat().st_mtime_ns if target.exists() else 0
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    if target.stat().st_mtime_ns <= previous:
        os.utime(target, ns=(previous + 1_000_000, previous + 1_000_000))


def errors(reader, dataset_id):
    window = reader.describe(dataset_id).window
    return sum(1 for row in reader.requests(dataset_id, window) if row.outcome != "success")


def points(reader, dataset_id):
    window = reader.describe(dataset_id).window
    return [(s.name, tuple(sorted(s.labels.items())), s.points[-1][1]) for s in reader.all_series(dataset_id, window)]


class Ticks:
    """A clock the test moves by hand."""

    def __init__(self):
        self.at = 100.0

    def __call__(self):
        return self.at


# --- request-row files ------------------------------------------------------------------

def test_a_row_file_added_while_running_is_listed_and_read(tmp_path):
    reader = Part1Fixtures(tmp_path, recheck_seconds=0)
    assert reader.datasets() == []
    put(shipped_rows()[0], tmp_path / "judge" / f"added{SUFFIX}")
    assert reader.datasets() == ["judge/added"]
    assert reader.describe("judge/added").dataset_id == "judge/added"


def test_a_row_file_that_changes_is_read_again(tmp_path):
    first, second = shipped_rows()[0], shipped_rows()[2]
    expected = [errors(Part1Fixtures(FIXTURES), f"corrected/{p.name[: -len(SUFFIX)]}") for p in (first, second)]
    assert expected[0] != expected[1], "the two shipped files must differ for this test to mean anything"

    reader = Part1Fixtures(tmp_path, recheck_seconds=0)
    target = tmp_path / "judge" / f"moving{SUFFIX}"
    put(first, target)
    assert errors(reader, "judge/moving") == expected[0]
    put(second, target)
    assert errors(reader, "judge/moving") == expected[1]


def test_a_row_file_that_is_removed_is_gone(tmp_path):
    reader = Part1Fixtures(tmp_path, recheck_seconds=0)
    target = tmp_path / "judge" / f"leaving{SUFFIX}"
    put(shipped_rows()[0], target)
    assert errors(reader, "judge/leaving") > 0
    target.unlink()
    assert reader.datasets() == []
    with pytest.raises(UnknownDataset):
        reader.describe("judge/leaving")


def test_a_half_written_row_file_is_refused_by_name_then_read_once_complete(tmp_path):
    reader = Part1Fixtures(tmp_path, recheck_seconds=0)
    target = tmp_path / "judge" / f"partial{SUFFIX}"
    whole = shipped_rows()[0].read_text(encoding="utf-8")
    target.parent.mkdir()
    target.write_text(whole[: len(whole) // 2], encoding="utf-8")
    with pytest.raises(UnreadableDataset) as refused:
        reader.describe("judge/partial")
    assert refused.value.dataset_id == "judge/partial" and target.name in refused.value.file
    assert refused.value.reason
    put(shipped_rows()[0], target)
    assert errors(reader, "judge/partial") > 0


def test_a_file_that_becomes_unreadable_is_not_answered_from_its_earlier_content(tmp_path):
    reader = Part1Fixtures(tmp_path, recheck_seconds=0)
    target = tmp_path / "judge" / f"broken{SUFFIX}"
    put(shipped_rows()[0], target)
    assert errors(reader, "judge/broken") > 0
    previous = target.stat().st_mtime_ns
    target.write_text("{ not json", encoding="utf-8")
    os.utime(target, ns=(previous + 1_000_000, previous + 1_000_000))
    with pytest.raises(UnreadableDataset):
        reader.describe("judge/broken")


@pytest.mark.parametrize("content", ["[1, 2, 3]", '"just a string"', "null"])
def test_a_row_file_that_is_not_a_json_object_is_refused(tmp_path, content):
    reader = Part1Fixtures(tmp_path, recheck_seconds=0)
    (tmp_path / "judge").mkdir()
    (tmp_path / "judge" / f"odd{SUFFIX}").write_text(content, encoding="utf-8")
    with pytest.raises(UnreadableDataset):
        reader.describe("judge/odd")


def test_the_directory_is_looked_at_again_only_after_the_interval(tmp_path):
    first, second = shipped_rows()[0], shipped_rows()[2]
    ticks = Ticks()
    reader = Part1Fixtures(tmp_path, recheck_seconds=5, now=ticks)
    target = tmp_path / "judge" / f"paced{SUFFIX}"
    put(first, target)
    assert reader.datasets() == ["judge/paced"]
    before = errors(reader, "judge/paced")

    put(second, target)
    put(first, tmp_path / "judge" / f"later{SUFFIX}")
    ticks.at += 4
    assert reader.datasets() == ["judge/paced"], "inside the interval the earlier listing stands"
    assert errors(reader, "judge/paced") == before

    ticks.at += 2
    assert reader.datasets() == ["judge/later", "judge/paced"]
    assert errors(reader, "judge/paced") != before


# --- time-series files ------------------------------------------------------------------

def test_a_series_file_added_while_running_is_listed_and_read(tmp_path):
    reader = Part2Fixtures(tmp_path, recheck_seconds=0)
    assert list(reader.datasets()) == []
    put(shipped_series()[0], tmp_path / "judge" / "added.json")
    assert list(reader.datasets()) == ["judge/added"]
    assert points(reader, "judge/added")


def test_a_series_file_that_changes_is_read_again(tmp_path):
    first, second = shipped_series()[0], shipped_series()[1]
    shipped = Part2Fixtures(FIXTURES)
    expected = [points(shipped, f"advanced/{p.stem}") for p in (first, second)]
    assert expected[0] != expected[1]

    reader = Part2Fixtures(tmp_path, recheck_seconds=0)
    target = tmp_path / "judge" / "moving.json"
    put(first, target)
    assert points(reader, "judge/moving") == expected[0]
    put(second, target)
    assert points(reader, "judge/moving") == expected[1]


def test_a_series_file_that_is_removed_is_gone(tmp_path):
    reader = Part2Fixtures(tmp_path, recheck_seconds=0)
    target = tmp_path / "judge" / "leaving.json"
    put(shipped_series()[0], target)
    assert points(reader, "judge/leaving")
    target.unlink()
    assert list(reader.datasets()) == []
    with pytest.raises(UnknownDataset):
        reader.describe("judge/leaving")


def test_a_half_written_series_file_is_refused_by_name_then_read_once_complete(tmp_path):
    reader = Part2Fixtures(tmp_path, recheck_seconds=0)
    target = tmp_path / "judge" / "partial.json"
    whole = shipped_series()[0].read_text(encoding="utf-8")
    target.parent.mkdir()
    target.write_text(whole[: len(whole) // 2], encoding="utf-8")
    assert list(reader.datasets()) == ["judge/partial"], "it is listed: its head says what it is"
    with pytest.raises(UnreadableDataset) as refused:
        reader.describe("judge/partial")
    assert target.name in refused.value.file
    put(shipped_series()[0], target)
    assert points(reader, "judge/partial")


def test_a_file_that_turns_into_a_series_file_joins_the_listing(tmp_path):
    reader = Part2Fixtures(tmp_path, recheck_seconds=0)
    target = tmp_path / "judge" / "late.json"
    target.parent.mkdir()
    target.write_text(json.dumps({"something": "else"}), encoding="utf-8")
    assert list(reader.datasets()) == []
    put(shipped_series()[0], target)
    assert list(reader.datasets()) == ["judge/late"]


def test_the_series_listing_is_looked_at_again_only_after_the_interval(tmp_path):
    ticks = Ticks()
    reader = Part2Fixtures(tmp_path, recheck_seconds=5, now=ticks)
    assert list(reader.datasets()) == []
    put(shipped_series()[0], tmp_path / "judge" / "paced.json")
    ticks.at += 4
    assert list(reader.datasets()) == []
    ticks.at += 2
    assert list(reader.datasets()) == ["judge/paced"]


# --- both, behind one port ---------------------------------------------------------------

def test_the_catalog_sees_files_of_both_kinds_arrive(tmp_path):
    catalog = FixtureCatalog([Part1Fixtures(tmp_path, recheck_seconds=0), Part2Fixtures(tmp_path, recheck_seconds=0)])
    assert list(catalog.datasets()) == []
    put(shipped_rows()[0], tmp_path / "judge" / f"rows{SUFFIX}")
    put(shipped_series()[0], tmp_path / "judge" / "series.json")
    assert sorted(catalog.datasets()) == ["judge/rows", "judge/series"]
    for dataset_id in catalog.datasets():
        assert catalog.describe(dataset_id).dataset_id == dataset_id
