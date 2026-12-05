"""Builders for the safety-chain tests: the shipped policy and a subject with plain defaults."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from core.safety.model import Approval, Controller, FieldChange, Subject, TargetChange
from core.safety.policy import parse_safety

ROOT = Path(__file__).resolve().parents[1]
BST = timezone(timedelta(hours=6))
DECISION = datetime(2026, 12, 3, 2, 5, tzinfo=BST)
TARGET = "DestinationRule/some-upstream"


def raw_policy() -> dict:
    return yaml.safe_load((ROOT / "config" / "safety.yaml").read_text(encoding="utf-8"))


def shipped_policy(**sections):
    """The shipped policy, with whole sections or keys inside a section replaced."""
    raw = raw_policy()
    for name, value in sections.items():
        if isinstance(value, dict) and isinstance(raw.get(name), dict):
            raw[name] = {**raw[name], **value}
        else:
            raw[name] = value
    return parse_safety(raw)


def ago(**how_long) -> datetime:
    return DECISION - timedelta(**how_long)


def human_change(change_id="CHG-1", who="someone@example.org", at=None, basis="committed_at", **more) -> TargetChange:
    more.setdefault("undone_by_action", True)
    more.setdefault("message", "tune the pool")
    return TargetChange(change_id, who, "human", at, basis if at is not None else None, **more)


def bot_change(change_id="CHG-B", who="ci-bot@example.org", at=None, **more) -> TargetChange:
    more.setdefault("undone_by_action", True)
    more.setdefault("message", "automated bump")
    return TargetChange(change_id, who, "bot", at, "committed_at" if at is not None else None, **more)


def argocd(self_heal=True, owns=True, **more) -> Controller:
    return Controller("argocd", {"name": "argocd", "app": "infra-mesh", "path": "infra/mesh", "self_heal": self_heal, **more}, owns)


def approval(role="sre", who="oncall@example.org", principal_class="human", names=()) -> Approval:
    """An approval; `names` are the holds the approver acknowledged by name."""
    return Approval(who, role, principal_class, acknowledged=tuple(names))


def subject(**overrides) -> Subject:
    """An action nothing stands in the way of except the missing approval."""
    base = Subject(
        action="open_revert_pr",
        target=TARGET,
        changes=(FieldChange("spec.limit", "200", "CHG-1"),),
        plan_key="plan-1",
        decision_time=DECISION,
        target_changes=(human_change(at=ago(minutes=90)),),
        ownership_declared=True,
        controllers=(argocd(self_heal=False),),
        objects=(TARGET,),
        kill_switch=False,
    )
    return replace(base, **overrides)
