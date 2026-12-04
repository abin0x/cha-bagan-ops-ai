"""Attribution: signal -> mechanism -> configuration field -> change.

A change is a candidate only when its field can produce a mechanism the telemetry shows.
Recency alone never makes a cause. When the evidence does not support a cause, the
result says so, lists what is missing and asks one question; it does not guess.
Confidence is a class backed by evidence kinds, never a percentage.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from core.attribution.evidence import Bundle, EvidenceRef, leaf_error_spans, matching, signals
from core.domain.telemetry import ChangeEvent

ROLES = ("cause", "amplifier")
KINDS = ("configuration", "workload", "dependency")
DIRECTIONS = ("decrease", "increase", "any")


class MechanismError(ValueError):
    pass


@dataclass(frozen=True)
class Mechanism:
    id: str
    role: str
    kind: str
    when: Tuple[str, ...]
    fields: Tuple[str, ...] = ()
    direction: str = "any"
    min_valid: Optional[float] = None
    scope: Optional[str] = None
    subject_label: Optional[str] = None
    requires: Tuple[str, ...] = ()


@dataclass(frozen=True)
class MechanismTable:
    mechanisms: Tuple[Mechanism, ...]
    canary_dominant_share: float = 0.9


def parse_mechanisms(data: Mapping[str, Any]) -> MechanismTable:
    if not isinstance(data, Mapping) or not data.get("mechanisms"):
        raise MechanismError("mechanism configuration needs a 'mechanisms' list")
    parsed = []
    for raw in data["mechanisms"]:
        if not raw.get("id") or not raw.get("when"):
            raise MechanismError(f"a mechanism needs 'id' and 'when': {raw!r}")
        role, kind, direction = raw.get("role", "cause"), raw.get("kind", "configuration"), raw.get("direction", "any")
        if role not in ROLES or kind not in KINDS or direction not in DIRECTIONS:
            raise MechanismError(f"mechanism {raw['id']!r}: unknown role, kind or direction")
        for pattern in raw.get("fields") or ():
            try:
                re.compile(pattern)
            except re.error as exc:
                raise MechanismError(f"mechanism {raw['id']!r}: bad field pattern {pattern!r}") from exc
        parsed.append(
            Mechanism(
                str(raw["id"]), role, kind, tuple(raw["when"]), tuple(raw.get("fields") or ()), direction,
                raw.get("min_valid"), raw.get("scope"), raw.get("subject_label"), tuple(raw.get("requires") or ()),
            )
        )
    share = float(data.get("canary_dominant_share", 0.9))
    if not (0 < share <= 1):
        raise MechanismError("canary_dominant_share must be above 0 and at most 1")
    return MechanismTable(tuple(parsed), share)


@dataclass(frozen=True)
class FieldDelta:
    change_id: str
    object: str
    field: str
    previous_value: Optional[str]
    current_value: Optional[str]
    commit_sha: Optional[str]
    author: Optional[str]
    effective_at: datetime
    mechanism: str


@dataclass(frozen=True)
class RuledOut:
    change_id: str
    reason: str


@dataclass(frozen=True)
class ActiveMechanism:
    id: str
    role: str
    kind: str
    evidence: Tuple[EvidenceRef, ...]


@dataclass(frozen=True)
class Cause:
    kind: str  # configuration | workload | dependency | platform_action
    object: str
    mechanism: str
    fields: Tuple[FieldDelta, ...] = ()
    scope: Optional[str] = None
    summary: str = ""


@dataclass(frozen=True)
class BlastRadius:
    affected: int
    total: int
    unit: str


@dataclass(frozen=True)
class PriorRemediation:
    change_id: str
    action: str
    target: str
    applied_value: Optional[str]
    at: datetime
    error_rate_before: Optional[Fraction]
    error_rate_after: Optional[Fraction]
    outcome: str  # worse | not_recovered | improved | unknown


@dataclass(frozen=True)
class RollbackTarget:
    valid: bool
    reasons: Tuple[str, ...]


@dataclass(frozen=True)
class Attribution:
    dataset_id: str
    status: str       # ATTRIBUTED | NEEDS_REVIEW | UNATTRIBUTED | NO_FAILURE
    confidence: str   # established | probable | possible | unknown
    cause: Optional[Cause]
    mechanisms: Tuple[ActiveMechanism, ...]
    amplifiers: Tuple[FieldDelta, ...]
    ruled_out: Tuple[RuledOut, ...]
    evidence: Tuple[EvidenceRef, ...]
    gaps: Tuple[str, ...]
    question: Optional[str]
    blast_radius: Optional[BlastRadius]
    prior_remediation: Optional[PriorRemediation]
    rollback_target: Optional[RollbackTarget]
    repeat_allowed: bool
    sources_searched: Tuple[str, ...]


def _number(value: Any) -> Optional[float]:
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _object(change: ChangeEvent) -> str:
    return f"{change.attributes.get('object_kind')}/{change.attributes.get('object_name')}"


def _effective(change: ChangeEvent) -> datetime:
    """When a change took effect: its sync time when known, else its commit time."""
    return change.attributes.get("synced_at") or change.at


def _delta(change: ChangeEvent, mechanism: str) -> FieldDelta:
    a = change.attributes
    return FieldDelta(
        change.id, _object(change), str(a.get("field")), a.get("previous_value"), a.get("current_value"),
        a.get("commit_sha"), a.get("author"), _effective(change), mechanism,
    )


def _candidates(mechanism: Mechanism, git: Sequence[ChangeEvent], live: Dict[Tuple[str, str], ChangeEvent]):
    """Changes whose field can produce this mechanism, and those ruled out with the reason."""
    kept: List[ChangeEvent] = []
    ruled: List[RuledOut] = []
    for change in git:
        field = str(change.attributes.get("field", ""))
        if not any(re.search(pattern, field) for pattern in mechanism.fields):
            continue
        newest = live[(_object(change), field)]
        if newest.id != change.id:
            ruled.append(RuledOut(change.id, f"superseded by {newest.id}: a later change set this field"))
            continue
        before, after = _number(change.attributes.get("previous_value")), _number(change.attributes.get("current_value"))
        if mechanism.direction != "any" and before is not None and after is not None:
            moved_down = after < before
            if (mechanism.direction == "decrease") != moved_down:
                ruled.append(RuledOut(change.id, f"wrong direction: {mechanism.id} needs a {mechanism.direction}"))
                continue
        kept.append(change)
    return kept, ruled


def _prior_remediation(bundle: Bundle) -> Optional[PriorRemediation]:
    actions = [c for c in bundle.changes if c.source == "platform_action"]
    if not actions:
        return None
    action = actions[-1]
    before_valid = before_errors = after_valid = after_errors = 0
    for bucket in bundle.report.timeline:
        if bucket.start < action.at:
            before_valid, before_errors = before_valid + bucket.valid, before_errors + bucket.errors
        else:
            after_valid, after_errors = after_valid + bucket.valid, after_errors + bucket.errors
    before = Fraction(before_errors, before_valid) if before_valid else None
    after = Fraction(after_errors, after_valid) if after_valid else None
    if before is None or after is None:
        outcome = "unknown"
    elif after > before:
        outcome = "worse"
    elif after * 2 > before:
        outcome = "not_recovered"
    else:
        outcome = "improved"
    a = action.attributes
    return PriorRemediation(
        action.id, str(a.get("action")), str(a.get("target")), a.get("applied_value"), action.at, before, after, outcome
    )


def _rollback_target(fields: Sequence[FieldDelta], table: Mapping[str, Mechanism], prior: Optional[PriorRemediation]):
    if not fields:
        return None
    reasons: List[str] = []
    for delta in fields:
        minimum = table[delta.mechanism].min_valid
        previous = _number(delta.previous_value)
        if delta.previous_value is None:
            reasons.append(f"{delta.field}: the previous value is not known")
        elif minimum is not None and previous is not None and previous < minimum:
            reasons.append(f"{delta.field}: previous value {delta.previous_value} is below the valid minimum {minimum:g}")
        if prior and prior.outcome in ("worse", "not_recovered") and prior.target == delta.object \
                and prior.applied_value == delta.previous_value:
            reasons.append(
                f"{delta.field}: value {delta.previous_value} was already applied by {prior.action} and did not recover"
            )
    return RollbackTarget(not reasons, tuple(reasons))


def _blast_radius(bundle: Bundle, pod: str) -> Optional[BlastRadius]:
    for group in (bundle.environment.get("pods") or {}).values():
        if pod in group:
            return BlastRadius(1, len(group), "replicas")
    return None


def _confidence(evidence: Sequence[EvidenceRef]) -> str:
    kinds = {"metric" if ref.kind == "requests" else ref.kind for ref in evidence} & {"metric", "log", "trace"}
    return {3: "established", 2: "probable", 1: "possible"}.get(len(kinds), "unknown")


def attribute(bundle: Bundle, table: MechanismTable) -> Attribution:
    data = bundle.dataset.dataset_id
    base = dict(dataset_id=data, sources_searched=bundle.sources_searched)
    if bundle.report.raw_errors == 0:
        return Attribution(
            status="NO_FAILURE", confidence="unknown", cause=None, mechanisms=(), amplifiers=(), ruled_out=(),
            evidence=(), gaps=(), question=None, blast_radius=None, prior_remediation=None, rollback_target=None,
            repeat_allowed=True, **base,
        )

    found = signals(bundle, table.canary_dominant_share)
    by_id = {m.id: m for m in table.mechanisms}
    git = [c for c in bundle.changes if c.source == "git" and _effective(c) <= bundle.dataset.decision_time]
    live: Dict[Tuple[str, str], ChangeEvent] = {}
    for change in git:  # oldest first, so the last one seen is the live value
        live[(_object(change), str(change.attributes.get("field", "")))] = change

    active: List[ActiveMechanism] = []
    amplifiers: List[FieldDelta] = []
    ruled_out: List[RuledOut] = []
    gaps: List[str] = []
    cause: Optional[Cause] = None
    cause_evidence: List[EvidenceRef] = []
    blast: Optional[BlastRadius] = None
    question: Optional[str] = None
    unexplained: List[str] = []

    for mechanism in table.mechanisms:
        refs = [ref for wanted in mechanism.when for ref in matching(found, wanted)]
        if not refs or not all(matching(found, needed) for needed in mechanism.requires):
            continue
        active.append(ActiveMechanism(mechanism.id, mechanism.role, mechanism.kind, tuple(dict.fromkeys(refs))))
        kept, ruled = _candidates(mechanism, git, live) if mechanism.fields else ([], [])
        ruled_out.extend(ruled)
        if mechanism.role == "amplifier":
            amplifiers.extend(_delta(change, mechanism.id) for change in kept)
            continue
        if cause is not None:
            continue
        if mechanism.kind == "configuration":
            commits = {c.attributes.get("commit_sha") for c in kept}
            if len(commits) == 1:
                deltas = tuple(_delta(change, mechanism.id) for change in kept)
                cause = Cause("configuration", deltas[0].object, mechanism.id, deltas, mechanism.scope,
                              f"{mechanism.id}: {len(deltas)} field(s) changed in one commit")
                cause_evidence = refs + [EvidenceRef(data, d.change_id, "change") for d in deltas]
            elif len(commits) > 1:
                question = f"{len(commits)} changes fit {mechanism.id}; which one took effect before the failures began?"
                gaps.append(f"{mechanism.id}: more than one change fits and nothing tells them apart")
                unexplained.append(mechanism.id)
            else:
                unexplained.append(mechanism.id)
        elif mechanism.kind == "workload":
            subjects = [
                s.labels[mechanism.subject_label] for s in bundle.series
                if mechanism.subject_label and mechanism.subject_label in s.labels
            ]
            if subjects:
                subject = subjects[0]
                cause = Cause("workload", subject, mechanism.id, summary=f"{mechanism.id} on {subject}")
                cause_evidence = refs
                blast = _blast_radius(bundle, subject)
        elif mechanism.kind == "dependency":
            leaves = [s for s in leaf_error_spans(bundle.spans) if s.kind == "SERVER"]
            if leaves:
                service = leaves[0].service
                cause = Cause("dependency", service, mechanism.id, summary=f"{service} answered with an error itself")
                # An amplifier at work (retries exhausted) is further evidence of the upstream failing.
                cause_evidence = refs + [ref for item in active if item.role == "amplifier" for ref in item.evidence]
                gaps.append(f"no change event explains the errors from {service}; sources searched: "
                            + ", ".join(bundle.sources_searched))

    prior = _prior_remediation(bundle)
    fields = cause.fields if cause else ()
    rollback = _rollback_target(fields, by_id, prior)
    repeat_allowed = True
    if prior and prior.outcome in ("worse", "not_recovered"):
        repeat_allowed = False
        cause_evidence = cause_evidence + [EvidenceRef(data, prior.change_id, "change")]
        if prior.outcome == "worse":
            mechanism_id = cause.mechanism if cause else "unknown"
            cause = Cause(
                "platform_action", prior.target, mechanism_id, fields, None,
                f"{prior.action} applied {prior.applied_value} at {prior.at.isoformat()} and the error rate rose",
            )

    for ref in cause_evidence:
        if ref.kind == "log":
            line = next((l for l in bundle.logs if l.id == ref.id), None)
            if line is not None and line.trace_id is None:
                gaps.append(f"log {line.id} has no trace id; it could not be joined to a trace")

    evidence = tuple(dict.fromkeys(cause_evidence))
    if cause is None:
        if unexplained:
            status = "NEEDS_REVIEW"
            gaps.append("mechanism identified (" + ", ".join(unexplained) + ") but no single change accounts for it")
            question = question or "Was a change made outside the sources searched (" + ", ".join(bundle.sources_searched) + ")?"
        else:
            status = "UNATTRIBUTED"
            missing = [kind for kind, items in (("metric series", bundle.series), ("log lines", bundle.logs), ("spans", bundle.spans)) if not items]
            gaps.append("no known failure mechanism is visible in the telemetry")
            if missing:
                gaps.append("no " + ", ".join(missing) + " for this window")
            question = "Which component produced these errors? No flag, counter, log or span shows it."
        confidence = "unknown"
    else:
        confidence = _confidence(evidence)
        status = "ATTRIBUTED" if confidence in ("established", "probable") else "NEEDS_REVIEW"
        if status == "NEEDS_REVIEW":
            gaps.append("only one kind of evidence supports this cause")
            question = question or "Can a second source (log or trace) confirm this mechanism?"

    return Attribution(
        status=status, confidence=confidence, cause=cause, mechanisms=tuple(active), amplifiers=tuple(amplifiers),
        ruled_out=tuple(ruled_out), evidence=evidence, gaps=tuple(dict.fromkeys(gaps)), question=question,
        blast_radius=blast, prior_remediation=prior, rollback_target=rollback, repeat_allowed=repeat_allowed, **base,
    )
