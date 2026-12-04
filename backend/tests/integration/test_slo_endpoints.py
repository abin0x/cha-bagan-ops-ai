"""The SLO API and the page, through HTTP. No database is needed for these."""
from dataclasses import replace
from datetime import timedelta

import pytest

from adapters.clock.clocks import FixtureClock, SystemClock
from config import container as composition
from core.decision.time_base import TimeBasesDiffer
from core.usecases.slo import evaluate_dataset


def get(client, path, **params):
    return client.get(path, params)


def test_dataset_list_comes_from_the_directory(client):
    body = client.get("/api/datasets").json()
    assert body["clock"] == "fixture"
    assert len(body["datasets"]) >= 16
    assert all(not name.endswith("index") for name in body["datasets"])


def test_report_carries_indicator_exclusions_and_ladder(client):
    name = client.get("/api/datasets").json()["datasets"][0]
    body = client.get(f"/api/datasets/{name}/slo").json()
    assert set(body) >= {"indicator", "exclusions", "ladder", "timeline", "time_base", "decision_time"}
    assert body["decision_time"] == body["window"]["end"]
    assert len(body["ladder"]["tiers"]) == 4
    assert body["ladder"]["comparison"] == ">="
    for rule in body["exclusions"]:
        assert {"removed", "without"} <= set(rule)


def test_objective_can_be_changed_without_loading_anything_again(client):
    name = client.get("/api/datasets").json()["datasets"][0]
    configured = client.get(f"/api/datasets/{name}/slo").json()
    relaxed = get(client, f"/api/datasets/{name}/slo", objective="0.99").json()
    assert relaxed["indicator"]["errors"] == configured["indicator"]["errors"]
    assert relaxed["indicator"]["burn"]["value"] == pytest.approx(configured["indicator"]["burn"]["value"] / 10)


def test_objective_of_one_is_reported_as_undefined(client):
    name = client.get("/api/datasets").json()["datasets"][0]
    response = get(client, f"/api/datasets/{name}/slo", objective="1")
    assert response.status_code == 200
    burn = response.json()["indicator"]["burn"]
    assert burn["value"] is None and burn["status"] == "no_budget"


@pytest.mark.parametrize("objective", ["0", "99.9", "abc", "-1"])
def test_bad_objective_is_a_400(client, objective):
    name = client.get("/api/datasets").json()["datasets"][0]
    response = get(client, f"/api/datasets/{name}/slo", objective=objective)
    assert response.status_code == 400
    assert response.json()["error"] == "bad_request"


def test_unknown_dataset_is_a_404_and_is_not_guessed(client):
    assert client.get("/api/datasets/original/no-such-thing/slo").status_code == 404
    assert client.get("/api/datasets/../etc/slo").status_code == 404


def test_as_of_outside_the_window_is_a_400(client):
    name = client.get("/api/datasets").json()["datasets"][0]
    response = get(client, f"/api/datasets/{name}/slo", as_of="2020-01-01T00:00:00+00:00")
    assert response.status_code == 400


def test_page_shows_the_three_parts(client):
    html = client.get("/").content.decode()
    for heading in ("Exclusions", "Burn-rate ladder", "Over time", "User-visible error rate"):
        assert heading in html


def test_page_contains_no_script(client):
    assert "<script" not in client.get("/").content.decode().lower()


# --- the wall clock over replayed telemetry ----------------------------------------------

@pytest.fixture
def system_clock_container(monkeypatch):
    box = composition.container()
    wall = replace(box, clock=SystemClock(), ports=replace(box.ports, clock="system"))
    monkeypatch.setattr(composition, "container", lambda: wall)
    from entrypoints.api import slo

    monkeypatch.setattr(slo, "container", lambda: wall)
    return wall


def test_with_the_system_clock_every_shipped_dataset_is_refused(system_clock_container):
    box = system_clock_container
    for dataset_id in box.metrics.datasets():
        with pytest.raises(TimeBasesDiffer) as refusal:
            evaluate_dataset(box.metrics, box.clock, box.slo_policy(), dataset_id, timedelta(minutes=5))
        assert refusal.value.allows_automatic_action is False


def test_api_refuses_with_409_and_says_why(client, system_clock_container):
    name = system_clock_container.metrics.datasets()[0]
    response = client.get(f"/api/datasets/{name}/slo")
    assert response.status_code == 409
    body = response.json()
    assert body["error"] == "time_bases_differ"
    assert "time bases differ" in body["message"]
    assert body["automatic_action_allowed"] is False


def test_page_shows_the_refusal_instead_of_numbers(client, system_clock_container):
    response = client.get("/")
    html = response.content.decode()
    assert response.status_code == 409
    assert "No decision is made" in html
    assert "Burn-rate ladder" not in html


def test_services_endpoint_lists_the_whole_directory(client):
    name = client.get("/api/datasets").json()["datasets"][0]
    body = client.get(f"/api/datasets/{name}/services").json()
    bases = {item["basis"] for item in body["services"]}
    assert bases == {"edge_requests", "no_edge_observations", "internal_metrics_only"}
    for item in body["services"]:
        assert (item["slo"] is None) == (not item["edge_path"])


def test_services_endpoint_is_refused_under_the_system_clock(client, system_clock_container):
    name = system_clock_container.metrics.datasets()[0]
    assert client.get(f"/api/datasets/{name}/services").status_code == 409


def test_diagnosis_endpoint_for_every_dataset(client):
    for name in client.get("/api/datasets").json()["datasets"]:
        response = client.get(f"/api/datasets/{name}/diagnosis")
        assert response.status_code == 200, name
        body = response.json()
        assert body["severity"]["level"] in ("SEV-1", "SEV-2", "SEV-3", None)
        assert body["attribution"]["confidence"] in ("established", "probable", "possible", "unknown")
        assert set(body["amplification"]) >= {"failed_attempt_rate", "attempts_per_failed_request", "load_amplification"}
        if body["proposal"]:
            assert body["proposal"]["adapter"] == "rules"
            assert body["proposal"]["accepted"] is True
        assert "%" not in str(body["attribution"]["cause"])


def test_diagnosis_is_refused_under_the_system_clock(client, system_clock_container):
    name = system_clock_container.metrics.datasets()[0]
    response = client.get(f"/api/datasets/{name}/diagnosis")
    assert response.status_code == 409
    assert response.json()["automatic_action_allowed"] is False


def test_advanced_diagnosis_does_not_move_the_shared_replay_clock(client, monkeypatch):
    from entrypoints.api import slo

    box = composition.container()
    advanced_id = "advanced/scenario-I"
    cutoff = box.metrics.describe(advanced_id).decision_time
    original_time = cutoff - timedelta(minutes=1)
    shared = replace(box, clock=FixtureClock(original_time))
    monkeypatch.setattr(slo, "container", lambda: shared)

    assert client.get(f"/api/datasets/{advanced_id}/diagnosis").status_code == 200
    assert shared.clock.now() == original_time
