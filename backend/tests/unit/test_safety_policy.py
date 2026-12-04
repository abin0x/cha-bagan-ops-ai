"""safety.yaml: what the check accepts and what it rejects."""
import copy

import pytest

from adapters.config.safety_file import load_safety
from adapters.config.store import ConfigStore
from core.safety.policy import SafetyPolicyError, parse_safety
from tests.safety_support import ROOT, raw_policy


def broken(change):
    raw = copy.deepcopy(raw_policy())
    change(raw)
    return raw


def test_the_shipped_file_is_valid():
    policy = load_safety(ROOT / "config" / "safety.yaml")
    assert policy.recency_window.total_seconds() == 30 * 60
    assert policy.recency_at_exactly_window == "pass"
    assert policy.emergency_pattern == "^EMERGENCY-"
    assert policy.revert_action == "open_revert_pr"


@pytest.mark.parametrize("change", [
    lambda raw: raw.update(surprise=1),
    lambda raw: raw["human_recency"].update(windw="30m"),
    lambda raw: raw["human_recency"].update(window="soon"),
    lambda raw: raw["human_recency"].update(window=0),
    lambda raw: raw["human_recency"].update(at_exactly_window="maybe"),
    lambda raw: raw["human_recency"].update(cleared_by=["janitor"]),
    lambda raw: raw["emergency"].update(pattern="(["),
    lambda raw: raw["emergency"].update(pattern=""),
    lambda raw: raw["blast_radius"].update(max_fields=0),
    lambda raw: raw["blast_radius"].update(max_objects="one"),
    lambda raw: raw["blast_radius"].update(max_objects=True),
    lambda raw: raw["autonomy"].update(level="L9"),
    lambda raw: raw["actions"]["roll_back"].update(level="high"),
    lambda raw: raw["actions"]["roll_back"].update(path="carrier-pigeon"),
    lambda raw: raw["actions"]["roll_back"].update(approval_roles="sre"),
    lambda raw: raw.update(revert_action="reboot"),
    lambda raw: raw.update(actions={}),
    lambda raw: raw["self_heal"]["controllers"].update(argocd={"self_heals": "declared"}),
    lambda raw: raw["self_heal"].update(unknown_controller="perhaps"),
    lambda raw: raw["sync_window"].update(default_timezone=""),
    lambda raw: raw.pop("emergency"),
    lambda raw: raw.update(order=raw["order"][:-1]),
    lambda raw: raw.update(order=raw["order"] + ["approval"]),
    lambda raw: raw.update(order=[*raw["order"][:-1], "vibes"]),
    lambda raw: raw.update(order="human_recency"),
])
def test_a_file_with_a_mistake_is_rejected(change):
    with pytest.raises(SafetyPolicyError):
        parse_safety(broken(change))


def test_not_a_mapping_is_rejected():
    for raw in (None, [], "order", 3):
        with pytest.raises(SafetyPolicyError):
            parse_safety(raw)


def test_no_guard_can_be_dropped_by_leaving_it_out_of_the_order():
    for name in raw_policy()["order"]:
        with pytest.raises(SafetyPolicyError, match="eight guards"):
            parse_safety(broken(lambda raw: raw["order"].remove(name)))


def test_the_last_valid_version_is_kept_when_the_file_is_made_invalid(tmp_path):
    path = tmp_path / "safety.yaml"
    path.write_text((ROOT / "config" / "safety.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    store = ConfigStore()
    store.register("safety", lambda: path, load_safety)
    assert store.get("safety").recency_window.total_seconds() == 1800

    path.write_text(path.read_text(encoding="utf-8").replace("window: 30m", "window: whenever"), encoding="utf-8")
    assert store.get("safety").recency_window.total_seconds() == 1800
    state = next(item for item in store.states() if item["name"] == "safety")
    assert state["state"] == "rejected" and "human_recency.window" in state["reason"]

    path.write_text(path.read_text(encoding="utf-8").replace("window: whenever", "window: 45m"), encoding="utf-8")
    assert store.get("safety").recency_window.total_seconds() == 2700


def test_a_missing_file_is_named_not_raised_as_a_crash(tmp_path):
    store = ConfigStore()
    store.register("safety", lambda: tmp_path / "safety.yaml", load_safety)
    state = next(item for item in store.states() if item["name"] == "safety")
    assert state["state"] == "unavailable" and "not found" in state["reason"]
