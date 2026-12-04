"""A configuration file that is wrong never takes the platform down.

Each test works on copies of the shipped files under a temporary directory, with the
store emptied before and after, so nothing leaks into or out of the other tests.
"""
import shutil
from pathlib import Path

import pytest
import yaml

from config import container as composition

pytestmark = pytest.mark.db

SHIPPED = Path(__file__).resolve().parents[2] / "config"
HEADER = "X-Configuration-Rejected"


def _reset():
    composition.configuration.forget()
    clear = getattr(composition.container, "cache_clear", None)
    if clear:
        clear()


@pytest.fixture
def files(tmp_path, settings):
    """Copies of the three files, with the platform pointed at them."""
    paths = {}
    for name, setting in (("slo", "SLO_CONFIG"), ("mechanisms", "MECHANISMS_CONFIG"), ("ports", "PORTS_CONFIG")):
        paths[name] = tmp_path / f"{name}.yaml"
        shutil.copy(SHIPPED / f"{name}.yaml", paths[name])
        setattr(settings, setting, paths[name])
    # The fixture directory is named relative to the backend; keep it findable from the copy.
    edit(paths["ports"], lambda doc: doc["metrics_query"].update(root=str(settings.BASE_DIR / "fixtures")))
    _reset()
    yield paths
    _reset()


def edit(path, change):
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def set_objective(path, value):
    def change(document):
        document["edge_defaults"]["objective"] = value
        for body in document["services"].values():
            body["objective"] = value
    edit(path, change)


def rejected_entry(client, file_name):
    files = client.get("/status").json()["configuration"]["files"]
    return next(item for item in files if item["file"] == file_name)


# --- a bad edit while a valid version is held ------------------------------------------------

BAD_SLO_EDITS = {
    "unknown key": (lambda doc: doc.update(objectve=0.99), "unknown key"),
    "wrong type": (lambda doc: doc["edge_defaults"].update(window_days="thirty"), "window_days"),
    "wrong type for a section": (lambda doc: doc.update(services="all of them"), "services"),
    "objective out of range": (lambda doc: doc["edge_defaults"].update(objective=1.5), "objective"),
    "objective of zero": (lambda doc: doc["edge_defaults"].update(objective=0), "objective"),
}


@pytest.mark.parametrize("case", sorted(BAD_SLO_EDITS))
def test_a_bad_policy_edit_is_rejected_and_the_last_valid_policy_is_served(client, db, files, case):
    change, expected_in_reason = BAD_SLO_EDITS[case]
    before = client.get("/slo")
    assert before.status_code == 200 and HEADER not in before
    assert "configuration" not in before.json()

    edit(files["slo"], change)
    after = client.get("/slo")

    assert after.status_code == 200
    body = after.json()
    assert body["objective"] == before.json()["objective"]
    assert body["window_days"] == before.json()["window_days"]
    rejected = body["configuration"]["rejected"]
    assert [item["file"] for item in rejected] == ["slo.yaml"]
    assert expected_in_reason in rejected[0]["reason"]
    assert rejected[0]["serving"] == "last_valid"
    assert "slo.yaml" in after[HEADER] and expected_in_reason in after[HEADER]

    entry = rejected_entry(client, "slo.yaml")
    assert entry["state"] == "rejected"
    assert entry["serving"] == "last_valid"
    assert expected_in_reason in entry["reason"]


def test_a_missing_policy_file_is_rejected_and_the_last_valid_policy_is_served(client, db, files):
    before = client.get("/slo").json()
    files["slo"].unlink()

    after = client.get("/slo")

    assert after.status_code == 200
    assert after.json()["objective"] == before["objective"]
    assert after.json()["configuration"]["rejected"][0]["reason"] == "file not found"
    assert "slo.yaml: file not found" in after[HEADER]
    entry = rejected_entry(client, "slo.yaml")
    assert (entry["state"], entry["serving"], entry["reason"]) == ("rejected", "last_valid", "file not found")


def test_a_policy_made_invalid_while_running_is_covered_until_it_is_fixed(client, db, files):
    set_objective(files["slo"], 0.99)
    assert client.get("/slo").json()["objective_text"] == "99%"

    files["slo"].write_text("services: [this is: not valid\n", encoding="utf-8")
    during = client.get("/slo")
    assert during.status_code == 200
    assert during.json()["objective_text"] == "99%"
    assert "not valid YAML" in during.json()["configuration"]["rejected"][0]["reason"]
    assert HEADER in during
    assert rejected_entry(client, "slo.yaml")["state"] == "rejected"

    shutil.copy(SHIPPED / "slo.yaml", files["slo"])
    set_objective(files["slo"], 0.995)
    fixed = client.get("/slo")
    assert fixed.status_code == 200
    assert fixed.json()["objective_text"] == "99.5%"
    assert "configuration" not in fixed.json() and HEADER not in fixed
    entry = rejected_entry(client, "slo.yaml")
    assert (entry["state"], entry["serving"], entry["reason"]) == ("valid", "current", None)


def test_evaluations_keep_running_on_the_last_valid_policy(client, db, files):
    name = client.get("/api/datasets").json()["datasets"][0]
    before = client.get(f"/api/datasets/{name}/slo").json()
    edit(files["slo"], lambda doc: doc["edge_defaults"].update(objective=7))

    for path in (f"/api/datasets/{name}/slo", f"/api/datasets/{name}/services", "/"):
        assert client.get(path).status_code == 200, path
    after = client.get(f"/api/datasets/{name}/slo").json()
    assert after["indicator"] == before["indicator"]
    assert after["configuration"]["rejected"][0]["file"] == "slo.yaml"


def test_a_bad_mechanism_table_is_rejected_and_diagnosis_uses_the_last_valid_one(client, db, files):
    name = client.get("/api/datasets").json()["datasets"][0]
    before = client.get(f"/api/datasets/{name}/diagnosis")
    assert before.status_code == 200

    edit(files["mechanisms"], lambda doc: doc.update(mecanisms=[]))
    after = client.get(f"/api/datasets/{name}/diagnosis")

    assert after.status_code == 200
    assert after.json()["attribution"] == before.json()["attribution"]
    rejected = after.json()["configuration"]["rejected"]
    assert rejected[0]["file"] == "mechanisms.yaml" and "unknown key" in rejected[0]["reason"]
    assert "mechanisms.yaml" in after[HEADER]
    entry = rejected_entry(client, "mechanisms.yaml")
    assert (entry["state"], entry["serving"]) == ("rejected", "last_valid")


def test_a_bad_ports_edit_is_rejected_and_the_adapters_in_use_stay(client, db, files):
    assert client.get("/api/datasets").status_code == 200

    edit(files["ports"], lambda doc: doc["clock"].update(adapter="sundial"))
    after = client.get("/api/datasets")

    assert after.status_code == 200
    assert after.json()["clock"] == "fixture"
    assert after.json()["configuration"]["rejected"][0]["file"] == "ports.yaml"
    entry = rejected_entry(client, "ports.yaml")
    assert (entry["state"], entry["serving"]) == ("rejected", "last_valid")
    assert "clock" in entry["reason"]


# --- nothing valid has ever been loaded ----------------------------------------------------

@pytest.mark.parametrize("problem", ["missing", "unknown key", "out of range", "not yaml"])
def test_with_no_valid_policy_ever_loaded_the_answer_is_503_with_the_reason(client, db, files, problem):
    if problem == "missing":
        files["slo"].unlink()
    elif problem == "unknown key":
        edit(files["slo"], lambda doc: doc.update(objectve=0.99))
    elif problem == "out of range":
        edit(files["slo"], lambda doc: doc["edge_defaults"].update(objective=1.5))
    else:
        files["slo"].write_text("services: [this is: not valid\n", encoding="utf-8")
    _reset()
    name = client.get("/api/datasets").json()["datasets"][0]

    for path in ("/slo", f"/api/datasets/{name}/slo", f"/api/datasets/{name}/services",
                 f"/api/datasets/{name}/diagnosis", "/"):
        response = client.get(path)
        assert response.status_code == 503, path
        body = response.json()
        assert body["error"] == "configuration-unavailable"
        assert body["file"] == "slo.yaml"
        assert body["configuration"]["rejected"][0]["reason"] in body["message"]
        assert body["configuration"]["rejected"][0]["serving"] == "nothing"
        assert "slo.yaml" in response[HEADER]

    status = client.get("/status")
    assert status.status_code == 200
    entry = next(item for item in status.json()["configuration"]["files"] if item["file"] == "slo.yaml")
    assert (entry["state"], entry["serving"]) == ("unavailable", "nothing")
    assert entry["reason"]
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"


def test_a_policy_that_was_never_valid_is_picked_up_once_it_is_fixed(client, db, files):
    good = files["slo"].read_text(encoding="utf-8")
    files["slo"].write_text("- just\n- a list\n", encoding="utf-8")
    _reset()
    assert client.get("/slo").status_code == 503

    files["slo"].write_text(good, encoding="utf-8")
    fixed = client.get("/slo")
    assert fixed.status_code == 200
    assert "configuration" not in fixed.json() and HEADER not in fixed


def test_with_no_valid_mechanism_table_diagnosis_is_503_and_the_rest_still_answers(client, db, files):
    edit(files["mechanisms"], lambda doc: doc.update(mechanisms="none"))
    _reset()
    name = client.get("/api/datasets").json()["datasets"][0]

    refused = client.get(f"/api/datasets/{name}/diagnosis")
    assert refused.status_code == 503
    assert refused.json()["error"] == "configuration-unavailable"
    assert refused.json()["file"] == "mechanisms.yaml"
    assert client.get(f"/api/datasets/{name}/slo").status_code == 200
    assert client.get("/status").status_code == 200


def test_with_no_valid_ports_file_every_data_request_is_503_and_health_still_answers(client, db, files):
    edit(files["ports"], lambda doc: doc.update(telepathy={"adapter": "x"}))
    _reset()

    for path in ("/api/datasets", "/slo", "/"):
        response = client.get(path)
        assert response.status_code == 503, path
        assert response.json()["error"] == "configuration-unavailable"
        assert response.json()["file"] == "ports.yaml"
        assert "telepathy" in response.json()["message"]

    assert client.get("/healthz").status_code == 200
    status = client.get("/status")
    assert status.status_code == 200
    assert status.json()["ports"] is None
    assert status.json()["configuration"]["state"] != "ok"
    assert client.get("/readyz").status_code == 200

    shutil.copy(SHIPPED / "ports.yaml", files["ports"])
    edit(files["ports"], lambda doc: doc["metrics_query"].update(root=str(Path(composition.settings.BASE_DIR) / "fixtures")))
    assert client.get("/api/datasets").status_code == 200


# --- readiness -------------------------------------------------------------------------------

def test_readiness_holds_and_reports_configuration_as_degraded_while_a_file_is_rejected(client, db, files):
    ready = client.get("/readyz").json()
    assert ready["checks"]["configuration"] == {"status": "ok", "rejected": []}
    assert "configuration" not in ready["degraded"]

    edit(files["slo"], lambda doc: doc["edge_defaults"].update(objective=1.5))
    response = client.get("/readyz")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert "configuration" in body["degraded"]
    check = body["checks"]["configuration"]
    assert check["status"] == "degraded"
    assert check["rejected"][0]["file"] == "slo.yaml"
    assert "objective" in check["rejected"][0]["reason"]
    assert check["rejected"][0]["serving"] == "last_valid"

    set_objective(files["slo"], 0.999)
    assert client.get("/readyz").json()["checks"]["configuration"]["status"] == "ok"


# --- files that pass the first checks but are still wrong ---------------------------------------

def test_a_check_that_stops_half_way_is_a_rejection_and_not_a_500(client, db, files):
    before = client.get("/slo").json()
    edit(files["slo"], lambda doc: doc.update(burn_rate_ladder=5))

    after = client.get("/slo")

    assert after.status_code == 200
    assert after.json()["objective"] == before["objective"]
    assert after.json()["configuration"]["rejected"][0]["file"] == "slo.yaml"
    assert rejected_entry(client, "slo.yaml")["state"] == "rejected"


def test_a_ports_file_naming_a_fixture_directory_that_does_not_exist_is_not_a_500(client, db, files):
    edit(files["ports"], lambda doc: doc["metrics_query"].update(root="no-such-directory"))
    _reset()
    name_list = client.get("/api/datasets")
    assert name_list.status_code == 200
    assert name_list.json()["datasets"] == []
    for path in ("/", "/slo", "/status", "/readyz"):
        assert client.get(path).status_code < 500, path
