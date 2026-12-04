"""The store that keeps the last valid version of a configuration file, on its own."""
import shutil
from pathlib import Path

import pytest
import yaml

from adapters.config.mechanisms_file import load_mechanisms
from adapters.config.ports_file import load_ports
from adapters.config.slo_file import load_slo
from adapters.config.store import REASON_LIMIT, ConfigStore, ConfigUnavailable, explain

SHIPPED = Path(__file__).resolve().parents[2] / "config"
LOADERS = {"slo": load_slo, "mechanisms": load_mechanisms, "ports": load_ports}
SECRET = "sk-live-4f9a7c21d8e04b6fa1c3"


def load_number(path):
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or set(document) != {"number"}:
        raise ValueError("needs exactly one key: number")
    if not isinstance(document["number"], int):
        raise ValueError("number must be a whole number")
    return document["number"]


@pytest.fixture
def one(tmp_path):
    path = tmp_path / "one.yaml"
    path.write_text("number: 1\n", encoding="utf-8")
    store = ConfigStore()
    store.register("one", lambda: path, load_number)
    return store, path


def state(store):
    (item,) = store.states()
    return item


def test_an_edit_applies_to_the_next_read(one):
    store, path = one
    assert store.get("one") == 1
    path.write_text("number: 2\n", encoding="utf-8")
    assert store.get("one") == 2
    assert (state(store)["state"], state(store)["serving"]) == ("valid", "current")
    assert store.rejected() == []


@pytest.mark.parametrize(
    "content, reason",
    [
        ("number: 2\nextra: 3\n", "needs exactly one key: number"),
        ("number: two\n", "number must be a whole number"),
        ("number: [2\n", "not valid YAML"),
        (None, "file not found"),
    ],
)
def test_a_bad_version_is_rejected_with_its_reason_and_the_last_valid_one_stays(one, content, reason):
    store, path = one
    assert store.get("one") == 1
    path.unlink() if content is None else path.write_text(content, encoding="utf-8")

    assert store.get("one") == 1
    item = state(store)
    assert (item["state"], item["serving"], item["file"]) == ("rejected", "last_valid", "one.yaml")
    assert reason in item["reason"]
    assert item["rejected_since"] and item["last_valid_loaded_at"]

    path.write_text("number: 5\n", encoding="utf-8")
    assert store.get("one") == 5
    assert state(store)["reason"] is None and state(store)["rejected_since"] is None


def test_with_nothing_valid_ever_loaded_the_store_says_which_file_and_why(one):
    store, path = one
    path.write_text("number: two\n", encoding="utf-8")
    with pytest.raises(ConfigUnavailable) as refusal:
        store.get("one")
    assert (refusal.value.file, refusal.value.reason) == ("one.yaml", "number must be a whole number")
    assert (state(store)["state"], state(store)["serving"]) == ("unavailable", "nothing")

    path.write_text("number: 3\n", encoding="utf-8")
    assert store.get("one") == 3


def test_forget_drops_the_last_valid_version(one):
    store, path = one
    assert store.get("one") == 1
    path.unlink()
    store.forget()
    with pytest.raises(ConfigUnavailable):
        store.get("one")


def test_a_file_applied_at_start_keeps_its_value_and_reports_a_waiting_edit(tmp_path):
    path = tmp_path / "ports.yaml"
    shutil.copy(SHIPPED / "ports.yaml", path)
    store = ConfigStore()
    store.register("ports", lambda: path, load_ports, reload=False)
    first = store.get("ports")

    path.write_text(path.read_text(encoding="utf-8") + "\n# a comment changes nothing\n", encoding="utf-8")
    assert "note" not in state(store)

    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["audit_store"]["adapter"] = "memory"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    assert store.get("ports") is first
    assert state(store)["state"] == "valid" and "restart" in state(store)["note"]

    path.write_text("clock: 5\n", encoding="utf-8")
    assert store.get("ports") is first
    assert (state(store)["state"], state(store)["serving"]) == ("rejected", "last_valid")


def test_a_directory_in_the_place_of_the_file_is_named_as_such(tmp_path):
    store = ConfigStore()
    store.register("slo", lambda: tmp_path, load_slo)
    with pytest.raises(ConfigUnavailable) as refusal:
        store.get("slo")
    assert refusal.value.reason == "a directory is in the place of the file"


@pytest.mark.parametrize("name", sorted(LOADERS))
@pytest.mark.parametrize(
    "content, expected",
    [
        (b"\xff\xfe\x00not text\x9d\n", "not UTF-8"),
        (b"key: [unclosed\n", "not valid YAML"),
        (b"- a\n- list\n", ""),
        (b"", ""),
        (b"# only a comment\n", ""),
        (b"just a sentence\n", ""),
        (b"42\n", ""),
    ],
)
def test_unreadable_content_is_rejected_with_a_plain_reason(tmp_path, name, content, expected):
    path = tmp_path / f"{name}.yaml"
    path.write_bytes(content)
    store = ConfigStore()
    store.register(name, lambda: path, LOADERS[name])

    with pytest.raises(ConfigUnavailable) as refusal:
        store.get(name)

    reason = refusal.value.reason
    assert expected in reason
    assert "Error" not in reason and "object" not in reason and "wrong type or shape" not in reason
    assert "\n" not in reason and len(reason) <= REASON_LIMIT


@pytest.mark.parametrize("name", sorted(LOADERS))
def test_the_shipped_files_load_through_the_store(name):
    store = ConfigStore()
    store.register(name, lambda: SHIPPED / f"{name}.yaml", LOADERS[name])
    assert store.get(name) is not None
    assert store.rejected() == []


def test_reasons_are_one_bounded_line_and_unexpected_failures_are_not_quoted():
    long = explain(ValueError("first line\nsecond line " + "x" * 1000))
    assert "\n" not in long and len(long) <= REASON_LIMIT
    assert SECRET not in explain(TypeError(f"cannot use {SECRET!r} here"))
    assert SECRET not in explain(KeyError(SECRET))


@pytest.mark.parametrize("name", sorted(LOADERS))
def test_a_secret_pasted_so_that_the_file_no_longer_parses_is_not_echoed(tmp_path, name):
    path = tmp_path / f"{name}.yaml"
    shipped = (SHIPPED / f"{name}.yaml").read_text(encoding="utf-8")
    path.write_text(f"{shipped}\nOPENAI_API_KEY={SECRET}\n  token: [{SECRET}\n", encoding="utf-8")
    store = ConfigStore()
    store.register(name, lambda: path, LOADERS[name])
    with pytest.raises(ConfigUnavailable) as refusal:
        store.get(name)
    assert "not valid YAML" in refusal.value.reason
    assert SECRET not in refusal.value.reason
    assert SECRET not in str(store.states())


def test_a_secret_under_an_unknown_key_is_not_echoed(tmp_path):
    path = tmp_path / "slo.yaml"
    path.write_text((SHIPPED / "slo.yaml").read_text(encoding="utf-8") + f"\napi_key: {SECRET}\n", encoding="utf-8")
    store = ConfigStore()
    store.register("slo", lambda: path, load_slo)
    with pytest.raises(ConfigUnavailable) as refusal:
        store.get("slo")
    assert "api_key" in refusal.value.reason
    assert SECRET not in refusal.value.reason


@pytest.mark.xfail(
    strict=True,
    reason="the validators in core/slo/policy.py repeat the offending value in their message "
           "(for example 'objective is not a number: <value>'); the messages must name the key only",
)
def test_a_secret_written_as_the_value_of_a_known_key_is_not_echoed(tmp_path):
    path = tmp_path / "slo.yaml"
    document = yaml.safe_load((SHIPPED / "slo.yaml").read_text(encoding="utf-8"))
    document["edge_defaults"]["objective"] = SECRET
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    store = ConfigStore()
    store.register("slo", lambda: path, load_slo)
    with pytest.raises(ConfigUnavailable) as refusal:
        store.get("slo")
    assert SECRET not in refusal.value.reason
