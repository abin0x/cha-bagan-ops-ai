"""The safety policy: guard order and every threshold. Parsed and checked here, so a file
that would leave a guard without its rule is rejected as a whole."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Dict, Mapping, Optional, Tuple

from core.slo.policy import PolicyError, parse_duration

GUARDS = (
    "human_recency", "emergency", "self_heal", "sync_window",
    "idempotency", "blast_radius", "autonomy", "approval",
)
LEVELS = ("L0", "L1", "L2", "L3")
PATHS = ("git", "direct")
ROLES = ("sre", "platform", "owner", "manager")


class SafetyPolicyError(ValueError):
    """safety.yaml does not describe a usable policy."""


@dataclass(frozen=True)
class ActionRule:
    name: str
    level: str                        # the lowest autonomy level at which the platform may take it
    path: str                         # git: through a pull request; direct: on the cluster
    approval_roles: Tuple[str, ...]   # empty: no approval needed
    idempotent: bool = False          # running it twice changes the target once
    reversible: bool = False          # it can be undone
    without_approval_at: Optional[str] = None   # from this level on, it runs with no named approval


@dataclass(frozen=True)
class ControllerRule:
    self_heals: str                   # declared | always | never
    key: Optional[str] = None         # the declared key that says so
    default: bool = False             # what the controller does when the key is absent


@dataclass(frozen=True)
class SafetyPolicy:
    order: Tuple[str, ...]
    recency_window: timedelta
    recency_at_exactly_window: str    # pass | hold
    recency_cleared_by: Tuple[str, ...]
    emergency_pattern: str
    emergency_cleared_by: Tuple[str, ...]
    controllers: Mapping[str, ControllerRule]
    unknown_controller_self_heals: bool
    correction_markers: Tuple[str, ...]
    ownership_cleared_by: Tuple[str, ...]
    window_default_timezone: str
    window_deny_kinds: Tuple[str, ...]
    window_allow_kinds: Tuple[str, ...]
    max_objects: int
    max_fields: int
    level: str
    kill_switch_level: str
    actions: Mapping[str, ActionRule]
    revert_action: str
    bots: Tuple[str, ...]
    unknown_principal: str            # human | bot
    approval_timeout: timedelta = timedelta(minutes=10)   # an approval request older than this escalates
    on_approval_timeout: str = "escalate"                  # the only answer: nothing is ever approved by waiting

    def action(self, name: str) -> Optional[ActionRule]:
        return self.actions.get(name)


def _mapping(raw: Any, where: str, keys: Tuple[str, ...], required: Tuple[str, ...] = ()) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise SafetyPolicyError(f"{where} must be a mapping")
    unknown = sorted(str(k) for k in set(raw) - set(keys))
    if unknown:
        raise SafetyPolicyError(f"unknown key(s) in {where}: {unknown}")
    missing = [k for k in required if k not in raw]
    if missing:
        raise SafetyPolicyError(f"{where} is missing {missing}")
    return raw


def _names(raw: Any, where: str, allowed: Optional[Tuple[str, ...]] = None, empty: bool = False) -> Tuple[str, ...]:
    if not isinstance(raw, (list, tuple)) or any(not isinstance(item, str) or not item.strip() for item in raw):
        raise SafetyPolicyError(f"{where} must be a list of names")
    if not raw and not empty:
        raise SafetyPolicyError(f"{where} must not be empty")
    if allowed is not None:
        wrong = [item for item in raw if item not in allowed]
        if wrong:
            raise SafetyPolicyError(f"{where}: {wrong} not among {list(allowed)}")
    return tuple(raw)


def _choice(raw: Any, where: str, allowed: Tuple[str, ...]) -> str:
    if not isinstance(raw, str) or raw not in allowed:
        raise SafetyPolicyError(f"{where} must be one of {list(allowed)}")
    return raw


def _count(raw: Any, where: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise SafetyPolicyError(f"{where} must be a whole number of at least 1")
    return raw


def _flag(raw: Any, where: str) -> bool:
    if not isinstance(raw, bool):
        raise SafetyPolicyError(f"{where} must be true or false")
    return raw


def _duration(raw: Any, where: str) -> timedelta:
    try:
        return parse_duration(raw)
    except PolicyError as exc:
        raise SafetyPolicyError(f"{where}: {exc}") from exc


def _pattern(raw: Any, where: str) -> str:
    if not isinstance(raw, str) or not raw:
        raise SafetyPolicyError(f"{where} must be a pattern")
    try:
        re.compile(raw)
    except re.error as exc:
        raise SafetyPolicyError(f"{where} is not a valid pattern") from exc
    return raw


def parse_safety(raw: Any) -> SafetyPolicy:
    top = _mapping(
        raw, "the safety policy",
        ("version", "order", "principals", "human_recency", "emergency", "self_heal", "sync_window",
         "blast_radius", "autonomy", "actions", "revert_action", "approval_timeout"),
        ("order", "human_recency", "emergency", "self_heal", "sync_window", "blast_radius", "autonomy",
         "actions", "revert_action"),
    )
    order = _names(top["order"], "order")
    if sorted(order) != sorted(GUARDS):
        raise SafetyPolicyError(f"order must name each of the eight guards exactly once: {list(GUARDS)}")

    principals = _mapping(top.get("principals") or {}, "principals", ("bots", "unknown"))
    bots = _names(principals.get("bots", []), "principals.bots", empty=True)
    unknown_principal = _choice(principals.get("unknown", "human"), "principals.unknown", ("human", "bot"))

    recency = _mapping(top["human_recency"], "human_recency", ("window", "at_exactly_window", "cleared_by"),
                       ("window", "at_exactly_window", "cleared_by"))
    emergency = _mapping(top["emergency"], "emergency", ("pattern", "cleared_by"), ("pattern", "cleared_by"))

    heal = _mapping(top["self_heal"], "self_heal",
                    ("controllers", "unknown_controller", "correction_markers", "not_established_cleared_by"),
                    ("controllers", "unknown_controller", "correction_markers", "not_established_cleared_by"))
    if not isinstance(heal["controllers"], Mapping):
        raise SafetyPolicyError("self_heal.controllers must be a mapping")
    controllers: Dict[str, ControllerRule] = {}
    for name, entry in heal["controllers"].items():
        where = f"self_heal.controllers.{name}"
        entry = _mapping(entry, where, ("self_heals", "key", "default"), ("self_heals",))
        mode = _choice(entry["self_heals"], f"{where}.self_heals", ("declared", "always", "never"))
        key = entry.get("key")
        if mode == "declared" and (not isinstance(key, str) or not key):
            raise SafetyPolicyError(f"{where}.key is required when self_heals is declared")
        controllers[str(name).lower()] = ControllerRule(mode, key, _flag(entry.get("default", False), f"{where}.default"))

    window = _mapping(top["sync_window"], "sync_window", ("default_timezone", "deny_kinds", "allow_kinds"),
                      ("default_timezone", "deny_kinds"))
    if not isinstance(window["default_timezone"], str) or not window["default_timezone"]:
        raise SafetyPolicyError("sync_window.default_timezone must be a timezone name")

    blast = _mapping(top["blast_radius"], "blast_radius", ("max_objects", "max_fields"), ("max_objects", "max_fields"))
    autonomy = _mapping(top["autonomy"], "autonomy", ("level", "kill_switch_level"), ("level", "kill_switch_level"))

    if not isinstance(top["actions"], Mapping) or not top["actions"]:
        raise SafetyPolicyError("actions must be a mapping with at least one action")
    actions: Dict[str, ActionRule] = {}
    for name, entry in top["actions"].items():
        where = f"actions.{name}"
        entry = _mapping(entry, where, ("level", "path", "approval_roles", "idempotent", "reversible",
                                        "without_approval_at"), ("level", "path", "approval_roles"))
        rule = ActionRule(
            str(name), _choice(entry["level"], f"{where}.level", LEVELS), _choice(entry["path"], f"{where}.path", PATHS),
            _names(entry["approval_roles"], f"{where}.approval_roles", ROLES, empty=True),
            _flag(entry.get("idempotent", False), f"{where}.idempotent"),
            _flag(entry.get("reversible", False), f"{where}.reversible"),
        )
        unattended = entry.get("without_approval_at")
        if unattended is not None:
            unattended = _choice(unattended, f"{where}.without_approval_at", LEVELS)
            # Only an idempotent, reversible action on the cluster may run with no named approval,
            # and never below the level it needs. A Git change always waits for a person.
            if not (rule.idempotent and rule.reversible) or rule.path != "direct":
                raise SafetyPolicyError(f"{where}.without_approval_at needs an idempotent, reversible, direct action")
            if LEVELS.index(unattended) < LEVELS.index(rule.level):
                raise SafetyPolicyError(f"{where}.without_approval_at must not be below its level {rule.level}")
        actions[str(name)] = ActionRule(rule.name, rule.level, rule.path, rule.approval_roles, rule.idempotent,
                                        rule.reversible, unattended)
    revert = top["revert_action"]
    if revert not in actions:
        raise SafetyPolicyError("revert_action must be one of the actions")
    timeout = _mapping(top.get("approval_timeout") or {"after": "10m", "on_timeout": "escalate"}, "approval_timeout",
                       ("after", "on_timeout"), ("after", "on_timeout"))

    return SafetyPolicy(
        order=order,
        recency_window=_duration(recency["window"], "human_recency.window"),
        recency_at_exactly_window=_choice(recency["at_exactly_window"], "human_recency.at_exactly_window", ("pass", "hold")),
        recency_cleared_by=_names(recency["cleared_by"], "human_recency.cleared_by", ROLES),
        emergency_pattern=_pattern(emergency["pattern"], "emergency.pattern"),
        emergency_cleared_by=_names(emergency["cleared_by"], "emergency.cleared_by", ROLES),
        controllers=controllers,
        unknown_controller_self_heals=_choice(
            heal["unknown_controller"], "self_heal.unknown_controller", ("self_heals", "does_not")) == "self_heals",
        correction_markers=_names(heal["correction_markers"], "self_heal.correction_markers"),
        ownership_cleared_by=_names(heal["not_established_cleared_by"], "self_heal.not_established_cleared_by", ROLES),
        window_default_timezone=window["default_timezone"],
        window_deny_kinds=_names(window["deny_kinds"], "sync_window.deny_kinds"),
        window_allow_kinds=_names(window.get("allow_kinds", []), "sync_window.allow_kinds", empty=True),
        max_objects=_count(blast["max_objects"], "blast_radius.max_objects"),
        max_fields=_count(blast["max_fields"], "blast_radius.max_fields"),
        level=_choice(autonomy["level"], "autonomy.level", LEVELS),
        kill_switch_level=_choice(autonomy["kill_switch_level"], "autonomy.kill_switch_level", LEVELS),
        actions=actions,
        revert_action=str(revert),
        bots=bots,
        unknown_principal=unknown_principal,
        approval_timeout=_duration(timeout["after"], "approval_timeout.after"),
        on_approval_timeout=_choice(timeout["on_timeout"], "approval_timeout.on_timeout", ("escalate",)),
    )
