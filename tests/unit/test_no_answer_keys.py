"""The decision code must work from telemetry alone.

The fixture index and the commentary keys inside each file ("errata", "corrections" and
similar) say what the intended answer is. Reading them to decide would be hard-coding.
"""
import builtins
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from adapters.fixtures.part1 import COMMENTARY_KEYS, Part1Fixtures
from core.slo.engine import evaluate

ROOT = Path(__file__).resolve().parents[2]
CODE_DIRS = ["core", "adapters", "entrypoints", "config"]
FORBIDDEN_WORDS = ["index.json", "errata", "corrections"]
BOUNDARY_FILE = Path("adapters/fixtures/part1.py")  # names the keys once, in order to drop them


def source_files():
    for folder in CODE_DIRS:
        yield from (ROOT / folder).rglob("*.py")
        yield from (ROOT / folder).rglob("*.yaml")
        yield from (ROOT / folder).rglob("*.html")


def test_no_code_mentions_the_index_or_the_commentary_keys():
    offenders = []
    for path in source_files():
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(ROOT)
        for word in FORBIDDEN_WORDS:
            for number, line in enumerate(text.splitlines(), 1):
                if word in line:
                    if relative == BOUNDARY_FILE and "COMMENTARY_KEYS" in line:
                        continue
                    offenders.append(f"{relative}:{number} mentions {word}")
    assert offenders == []


def test_commentary_keys_are_dropped_at_the_boundary(fixtures):
    assert {"errata", "corrections"} <= COMMENTARY_KEYS
    seen = set()
    for dataset_id in fixtures.dataset_ids():
        document = fixtures._document(dataset_id)
        assert not (COMMENTARY_KEYS & set(document)), dataset_id
        seen.add(dataset_id)
    assert len(seen) >= 16


def test_no_scenario_letter_or_title_reaches_the_core(fixtures):
    for dataset_id in fixtures.dataset_ids():
        assert "title" not in fixtures._document(dataset_id)
        assert "scenario" not in fixtures._document(dataset_id)


def _tampered_copy(tmp_path):
    """The fixtures with no index and with every commentary key replaced by a lie."""
    target = tmp_path / "fixtures"
    target.mkdir()
    (target / "corrected").mkdir()
    for path in list((ROOT / "fixtures").glob("*.compact.json")) + list((ROOT / "fixtures/corrected").glob("*.compact.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        for key in COMMENTARY_KEYS:
            document[key] = ["the answer is something else entirely", {"burn_rate": 9999}]
        out = target / path.relative_to(ROOT / "fixtures")
        out.write_text(json.dumps(document), encoding="utf-8")
    assert not list(target.rglob("index.json"))
    return target


def test_results_do_not_change_when_the_index_is_gone_and_the_commentary_lies(tmp_path, fixtures, policy):
    tampered = Part1Fixtures(_tampered_copy(tmp_path))
    assert tampered.dataset_ids() == fixtures.dataset_ids()
    for dataset_id in fixtures.dataset_ids():
        original = evaluate(fixtures.requests(dataset_id, fixtures.describe(dataset_id).window), policy, fixtures.describe(dataset_id))
        changed = evaluate(tampered.requests(dataset_id, tampered.describe(dataset_id).window), policy, tampered.describe(dataset_id))
        assert original == changed, dataset_id


def test_the_index_file_is_never_opened(monkeypatch, policy):
    opened = []
    real_open = builtins.open

    def spy(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    source = Part1Fixtures(ROOT / "fixtures")
    for dataset_id in source.dataset_ids():
        info = source.describe(dataset_id)
        evaluate(source.requests(dataset_id, info.window), policy, info)
    assert opened, "the adapter reads the dataset files"
    assert not [name for name in opened if name.replace("\\", "/").endswith("index.json")]


@pytest.mark.slow
def test_a_regenerated_seed_is_recounted_not_remembered(tmp_path, policy):
    """Regenerate the fixtures with another seed and compare the engine with a plain recount."""
    out = tmp_path / "regenerated"
    subprocess.run(
        [sys.executable, "-I", str(ROOT / "tools" / "make_fixtures.py"), "--seed", "424242", "--out", str(out), "--skip-advanced"],
        check=True, capture_output=True, cwd=tmp_path,
    )
    shutil.rmtree(out / "advanced", ignore_errors=True)
    source = Part1Fixtures(out)
    assert source.dataset_ids()
    for dataset_id in source.dataset_ids():
        document = json.loads(source._path(dataset_id).read_text(encoding="utf-8"))
        columns = document["request_observations"]["columns"]
        rows = [dict(zip(columns, row)) for row in document["request_observations"]["rows"]]
        kept = [r for r in rows if not r["is_canary"] and not r["mesh_rejected"] and r["attempt_number"] <= 1]
        info = source.describe(dataset_id)
        report = evaluate(source.requests(dataset_id, info.window), policy, info)
        assert report.total_rows == len(rows)
        assert report.valid == len(kept)
        assert report.errors == sum(1 for r in kept if r["outcome"] == "error")
