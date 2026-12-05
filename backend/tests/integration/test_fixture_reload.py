"""A dataset file dropped into the fixture directory of a running platform is served,
and a file that changes is served with its new figures, with no restart in between.
"""
import os
import shutil
from pathlib import Path

import pytest
import yaml

from config import container as composition
from tests.conftest import FIXTURES

pytestmark = pytest.mark.db

SHIPPED = Path(__file__).resolve().parents[2] / "config"
SUFFIX = ".compact.json"


def _reset():
    composition.configuration.forget()
    composition.container.cache_clear()


@pytest.fixture
def root(tmp_path, settings):
    """An empty fixture directory, with the platform pointed at it and told to look at it
    on every request."""
    folder = tmp_path / "fixtures"
    folder.mkdir()
    document = yaml.safe_load((SHIPPED / "ports.yaml").read_text(encoding="utf-8"))
    document["metrics_query"].update(root=str(folder), recheck_seconds=0)
    ports = tmp_path / "ports.yaml"
    ports.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    settings.PORTS_CONFIG = ports
    _reset()
    yield folder
    _reset()


def put(source, target):
    previous = target.stat().st_mtime_ns if target.exists() else 0
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    if target.stat().st_mtime_ns <= previous:
        os.utime(target, ns=(previous + 1_000_000, previous + 1_000_000))


def listed(client):
    return client.get("/api/datasets").json()["datasets"]


def figures(client, dataset_id):
    response = client.get(f"/api/datasets/{dataset_id}/slo")
    assert response.status_code == 200, response.content
    indicator = response.json()["indicator"]
    return {key: indicator.get(key) for key in ("valid", "errors", "error_rate")}


def cause(client, dataset_id):
    response = client.get(f"/api/datasets/{dataset_id}/diagnosis")
    assert response.status_code == 200, response.content
    attribution = response.json()["attribution"]
    return attribution["status"], (attribution.get("cause") or {}).get("object")


def two_that_differ(client_figures, candidates):
    """Two shipped files whose figures differ, found by reading them, not by name."""
    first = candidates[0]
    for other in candidates[1:]:
        if client_figures(other) != client_figures(first):
            return first, other
    raise AssertionError("every shipped file gives the same figures")


def test_a_row_file_dropped_in_is_served_and_follows_its_changes(client, db, root):
    assert listed(client) == []
    shipped = sorted((FIXTURES / "corrected").glob(f"*{SUFFIX}"))

    # What the shipped files give, read through the same API from a directory of their own.
    for path in shipped:
        put(path, root / "known" / path.name)
    known = {path: figures(client, f"known/{path.name[: -len(SUFFIX)]}") for path in shipped}
    first, second = two_that_differ(known.get, shipped)

    target = root / "judge" / f"dropped{SUFFIX}"
    put(first, target)
    assert "judge/dropped" in listed(client)
    assert figures(client, "judge/dropped") == known[first]
    status, _ = cause(client, "judge/dropped")
    assert status in ("ATTRIBUTED", "NEEDS_REVIEW", "UNATTRIBUTED", "NO_FAILURE", "WITHIN_OBJECTIVE")
    for path in ("/slo", "/services", "/observations", "/revisions"):
        assert client.get(path, {"dataset": "judge/dropped"}).status_code == 200, path

    put(second, target)
    assert figures(client, "judge/dropped") == known[second], "the figures of the earlier content are gone"
    assert client.get("/slo", {"dataset": "judge/dropped"}).status_code == 200


def test_a_series_file_dropped_in_is_served_and_follows_its_changes(client, db, root):
    shipped = sorted(p for p in (FIXTURES / "advanced").glob("*.json") if '"step_seconds"' in p.read_text(encoding="utf-8")[:600])
    for path in shipped[:4]:
        put(path, root / "known" / path.name)
    known = {path: figures(client, f"known/{path.stem}") for path in shipped[:4]}
    first, second = two_that_differ(known.get, shipped[:4])

    target = root / "judge" / "dropped.json"
    put(first, target)
    assert "judge/dropped" in listed(client)
    assert figures(client, "judge/dropped") == known[first]
    assert cause(client, "judge/dropped") == cause(client, f"known/{first.stem}")

    put(second, target)
    assert figures(client, "judge/dropped") == known[second]
    assert cause(client, "judge/dropped") == cause(client, f"known/{second.stem}")


def test_a_removed_file_is_no_longer_served(client, db, root):
    target = root / "judge" / f"leaving{SUFFIX}"
    put(sorted((FIXTURES / "corrected").glob(f"*{SUFFIX}"))[0], target)
    assert client.get("/api/datasets/judge/leaving/slo").status_code == 200
    target.unlink()
    assert listed(client) == []
    assert client.get("/api/datasets/judge/leaving/slo").status_code == 404


@pytest.mark.parametrize("path", ["/api/datasets/judge/partial/slo", "/api/datasets/judge/partial/diagnosis",
                                  "/api/datasets/judge/partial/services", "/slo?dataset=judge/partial", "/?dataset=judge/partial"])
def test_a_half_written_file_is_answered_with_its_name_and_the_reason_not_a_500(client, db, root, path):
    whole = sorted((FIXTURES / "corrected").glob(f"*{SUFFIX}"))[0]
    target = root / "judge" / f"partial{SUFFIX}"
    target.parent.mkdir()
    target.write_text(whole.read_text(encoding="utf-8")[:5000], encoding="utf-8")

    response = client.get(path)
    assert response.status_code == 503
    body = response.json()
    assert body["error"] == "dataset-unreadable"
    assert body["dataset"] == "judge/partial" and target.name in body["file"]
    assert body["message"]

    put(whole, target)
    assert client.get(path).status_code == 200


def test_the_shipped_configuration_looks_again_within_a_second_or_two():
    from adapters.config.ports_file import load_ports

    ports = load_ports(SHIPPED / "ports.yaml")
    assert 0 <= ports.fixtures_recheck_seconds <= 2
