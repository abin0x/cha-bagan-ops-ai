"""Gathers what the guards need from the evidence already collected for attribution.

Nothing here decides anything. Text from logs and commit messages is matched against
patterns from the policy and otherwise carried as data."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from typing import Any, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from core.attribution.engine import Attribution, _Changes, _object
from core.attribution.evidence import Bundle
from core.domain.telemetry import ChangeEvent
from core.safety.model import (
    BOT, HUMAN, PLATFORM, Approval, Controller, Correction, FieldChange, PriorApplication, Subject, TargetChange,
)
from core.safety.policy import SafetyPolicy

REVERTIBLE_CAUSES = ("configuration", "platform_action")
NOT_ACTORS = ("gitops", "platform_action")


@dataclass(frozen=True)
class Runtime:
    """What is true at the moment of the decision and is not in the telemetry."""

    kill_switch: Optional[bool] = False            # None: could not be read
    approvals: Tuple[Approval, ...] = ()
    applied_keys: FrozenSet[str] = frozenset()
    in_flight_keys: FrozenSet[str] = frozenset()
    autonomy_level: Optional[str] = None           # set on the incident by a named SRE; None: the policy's


def normalise(name: str) -> str:
    """One spelling for an object named by kind and name, by file path or by API resource."""
    text = re.sub(r"\.ya?ml$", "", str(name).strip().lower())
    kind, slash, rest = text.partition("/")
    if slash and kind.endswith("s"):
        kind = kind[:-1]
    return f"{kind}{slash}{rest}"


def same_object(one: str, other: str) -> bool:
    return normalise(one) == normalise(other)


def plan_key(action: str, target: str, changes: Sequence[FieldChange]) -> str:
    parts = [action, normalise(target)] + sorted(f"{c.field}={c.to_value}" for c in changes)
    return "plan-" + hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def classify(name: Optional[str], policy: SafetyPolicy, platform: Sequence[str], humans: Sequence[str] = ()) -> str:
    if not name or not str(name).strip():
        return policy.unknown_principal
    low = str(name).lower()
    if low in {str(item).lower() for item in humans}:
        return HUMAN
    if any(str(item).lower() in low for item in platform if item):
        return PLATFORM
    if any(item.lower() in low for item in policy.bots):
        return BOT
    return HUMAN


def _mentions(text: str, target: str) -> bool:
    low = text.lower()
    for spelling in {str(target).lower(), normalise(target)}:
        if re.search(re.escape(spelling) + r"(?![\w.-])", low):
            return True
    return False


def revert_fields(attribution: Attribution) -> Tuple[FieldChange, ...]:
    """The fields a revert of the attributed cause would set, or nothing when the cause
    is not a change that can be reverted."""
    cause = attribution.cause
    if cause is None or cause.kind not in REVERTIBLE_CAUSES or not cause.fields:
        return ()
    return tuple(
        FieldChange(str(delta.field), None if delta.previous_value is None else str(delta.previous_value),
                    delta.change_id, delta.mechanism)
        for delta in cause.fields
    )


def _target_change(change: ChangeEvent, history: _Changes, policy: SafetyPolicy, humans, undone: bool) -> TargetChange:
    a = change.attributes
    platform = history.cfg.platform_identities
    author = history.actor(change)
    kind = classify(author, policy, platform, humans)
    principal, via = author, None
    merger = a.get("merged_by")
    if kind != HUMAN and merger and classify(merger, policy, platform, humans) == HUMAN:
        principal, kind, via = str(merger), HUMAN, "merged_by"
    effective = history.effective(change)
    basis = None
    if effective is not None:
        if change.source != "git":
            basis = "recorded_at"
        else:
            basis = "synced_at" if (a.get("synced_at") is not None or effective != change.at) else "committed_at"
    message = a.get("message")
    flag = a.get("is_emergency")
    return TargetChange(
        id=change.id, principal=str(principal) if principal else "an unnamed author", principal_class=kind,
        effective_at=effective, time_basis=basis, message=message if isinstance(message, str) else None,
        declared_emergency=flag if isinstance(flag, bool) else None, undone_by_action=undone,
        author=str(author) if author else None, via=via,
    )


def _owns(declared: Mapping[str, Any], repository: Optional[str], file_path: Optional[str]) -> bool:
    """Whether a controller's declared path covers the target. A controller that declares
    no path, or a target whose repository is unknown, is taken as covered."""
    path = declared.get("path")
    if not isinstance(path, str) or not path.strip() or not repository:
        return True
    path, repository = path.strip("/").lower(), str(repository).strip("/").lower()
    full = f"{repository}/{str(file_path or '').strip('/').lower()}".rstrip("/")
    return path == repository or repository.startswith(path + "/") or full == path or full.startswith(path + "/")


def build_subject(
    bundle: Bundle, attribution: Attribution, policy: SafetyPolicy, runtime: Runtime, action: Optional[str] = None,
) -> Optional[Subject]:
    fields = revert_fields(attribution)
    if not fields:
        return None
    cause = attribution.cause
    target = cause.object
    action = action or policy.revert_action
    undone_ids = {change.undoes for change in fields}
    history = _Changes(bundle)
    environment = bundle.environment or {}
    humans = environment.get("human_principals") if isinstance(environment.get("human_principals"), (list, tuple)) else ()

    target_changes: List[TargetChange] = []
    repository = file_path = None
    for change in bundle.changes:
        undone = change.id in undone_ids
        if change.source in NOT_ACTORS and not undone:
            continue
        if not undone and not (history.mutating(change) and same_object(_object(change), target)):
            continue
        when = history.effective(change)
        if when is not None and when > bundle.decision:
            continue
        target_changes.append(_target_change(change, history, policy, humans, undone))
        if undone and repository is None:
            repository = change.attributes.get("repository") or change.attributes.get("repo")
            file_path = change.attributes.get("path")

    declared = environment.get("controllers")
    ownership_declared = isinstance(declared, (list, tuple))
    controllers = tuple(
        Controller(str(item["name"]), dict(item), _owns(item, repository, file_path))
        for item in (declared if ownership_declared else ())
        if isinstance(item, Mapping) and item.get("name")
    )
    owners = [c for c in controllers if c.owns_target]

    reapplies: List[Correction] = []
    contention: List[str] = []
    markers = [m.lower() for m in policy.correction_markers]
    for line in bundle.logs:
        text = str(line.message)
        if not _mentions(text, target):
            continue
        service = str(line.service).lower()
        owner = next((c for c in owners if c.name.lower() in service), None)
        if owner is not None and any(m in text.lower() for m in markers):
            reapplies.append(Correction(line.id, owner.name, line.timestamp, "log"))
        elif any(str(identity).lower() in service for identity in history.cfg.platform_identities if identity):
            contention.append(line.id)
    for change in bundle.changes:
        if change.source != "gitops" or (change.at is not None and change.at > bundle.decision):
            continue
        a = change.attributes
        owner = next((c for c in owners if c.name.lower() == str(a.get("controller", "")).lower()), None)
        text = " ".join(str(a.get(key, "")) for key in ("event", "result", "message")).lower()
        if owner is None or not any(m in text for m in markers):
            continue
        app, named = owner.declared.get("app"), a.get("app") or a.get("name")
        if app and named and str(app) != str(named):
            continue
        reapplies.append(Correction(change.id, owner.name, change.at, "gitops"))

    prior: List[PriorApplication] = []
    earlier = attribution.prior_remediation
    if earlier is not None and same_object(earlier.target, target):
        prior.append(PriorApplication(
            earlier.change_id, earlier.action, None if earlier.applied_value is None else str(earlier.applied_value),
            earlier.outcome, earlier.at,
        ))

    windows = environment.get("sync_windows")
    pattern = environment.get("declared_emergency_pattern")
    objects = tuple(dict.fromkeys(delta.object for delta in cause.fields))
    return Subject(
        action=action, target=target, changes=fields, plan_key=plan_key(action, target, fields),
        decision_time=bundle.decision, target_changes=tuple(target_changes),
        ownership_declared=ownership_declared, controllers=controllers, reapplies=tuple(reapplies),
        contention_evidence=tuple(contention),
        sync_windows=tuple(w for w in windows if isinstance(w, Mapping)) if isinstance(windows, (list, tuple)) else None,
        prior=tuple(prior), applied_keys=runtime.applied_keys, in_flight_keys=runtime.in_flight_keys,
        objects=objects, kill_switch=runtime.kill_switch, approvals=runtime.approvals,
        declared_emergency_pattern=pattern if isinstance(pattern, str) else None,
        autonomy_level=runtime.autonomy_level,
    )


def with_values(subject: Subject, values: Mapping[str, Any]) -> Subject:
    """The same action with the values a named approver set. Only fields the action already
    sets may be given a value: an edit never adds a field or an object."""
    fields = {change.field for change in subject.changes}
    unknown = sorted(str(name) for name in values if name not in fields)
    if unknown:
        raise ValueError(f"the action does not set {', '.join(unknown)}")
    changes = tuple(
        replace(change, to_value=None if values[change.field] is None else str(values[change.field]))
        if change.field in values else change
        for change in subject.changes
    )
    return replace(subject, changes=changes, plan_key=plan_key(subject.action, subject.target, changes))


def action_subject(
    bundle: Bundle, policy: SafetyPolicy, runtime: Runtime, *, action: str, target: str,
    changes: Sequence[FieldChange],
) -> Subject:
    """An action on an object the attributed change did not touch, such as one route.
    The facts are gathered for that object: changes made to it, controllers, windows."""
    history = _Changes(bundle)
    environment = bundle.environment or {}
    humans = environment.get("human_principals") if isinstance(environment.get("human_principals"), (list, tuple)) else ()
    target_changes = []
    for change in bundle.changes:
        if change.source in NOT_ACTORS or not history.mutating(change) or not same_object(_object(change), target):
            continue
        when = history.effective(change)
        if when is not None and when > bundle.decision:
            continue
        target_changes.append(_target_change(change, history, policy, humans, False))
    declared = environment.get("controllers")
    ownership_declared = isinstance(declared, (list, tuple))
    controllers = tuple(
        Controller(str(item["name"]), dict(item), _owns(item, None, None))
        for item in (declared if ownership_declared else ())
        if isinstance(item, Mapping) and item.get("name")
    )
    windows = environment.get("sync_windows")
    pattern = environment.get("declared_emergency_pattern")
    changes = tuple(changes)
    return Subject(
        action=action, target=target, changes=changes, plan_key=plan_key(action, target, changes),
        decision_time=bundle.decision, target_changes=tuple(target_changes),
        ownership_declared=ownership_declared, controllers=controllers,
        sync_windows=tuple(w for w in windows if isinstance(w, Mapping)) if isinstance(windows, (list, tuple)) else None,
        applied_keys=runtime.applied_keys, in_flight_keys=runtime.in_flight_keys, objects=(target,),
        kill_switch=runtime.kill_switch, approvals=runtime.approvals,
        declared_emergency_pattern=pattern if isinstance(pattern, str) else None,
        autonomy_level=runtime.autonomy_level,
    )
