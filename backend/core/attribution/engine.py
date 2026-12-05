"""Attribution: signal -> mechanism -> configuration field -> change.

A change is a candidate only when its field can produce a mechanism the telemetry shows,
on an object that belongs to the failing upstream. Recency alone never makes a cause.
When the evidence does not support a cause, the result says so, lists what is missing
and asks one question; it does not guess. Confidence is a class backed by evidence
kinds, never a percentage.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from core.attribution.evidence import (
    Bundle, EvidenceRef, Settings, Signals, leaf_error_spans, matching, signals, trace_gaps,
)
from core.attribution.excerpt import excerpt_around
from core.domain.telemetry import ChangeEvent
from core.slo.policy import PolicyError, parse_duration

ROLES = ("cause", "amplifier")
KINDS = ("configuration", "workload", "dependency")
DIRECTIONS = ("decrease", "increase", "any")
MECHANISM_KEYS = {
    "id", "role", "kind", "when", "fields", "direction", "min_valid", "scope", "subject_label", "requires",
    "describe", "field_signals",
}
TOP_KEYS = {"mechanisms", "canary_dominant_share", "settings", "injection_patterns", "severity"}
SETTING_KEYS = {
    "change_lookback", "signal_window", "signal_min_increase", "signal_rise_factor", "onset_tolerance",
    "max_onset_delay", "ended_after", "mutating_verbs", "platform_identities", "drift_events",
}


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
    describe: str = ""
    # field pattern -> the counter that shows this field's own limit being hit
    field_signals: Tuple[Tuple[str, str], ...] = ()


@dataclass(frozen=True)
class MechanismTable:
    mechanisms: Tuple[Mechanism, ...]
    canary_dominant_share: float = 0.9
    settings: Settings = Settings()
    severity: Optional[Any] = None  # parsed by core.decision.severity


def _pattern(text: Any, where: str) -> str:
    try:
        re.compile(str(text))
    except re.error as exc:
        raise MechanismError(f"{where}: not a valid pattern: {text!r}") from exc
    return str(text)


def _parse_settings(raw: Any, patterns: Any) -> Settings:
    raw = raw or {}
    if not isinstance(raw, Mapping):
        raise MechanismError("settings must be a mapping")
    unknown = set(raw) - SETTING_KEYS
    if unknown:
        raise MechanismError(f"unknown key(s) in settings: {sorted(unknown)}")
    base = Settings()
    values: Dict[str, Any] = {}
    for key in ("change_lookback", "signal_window", "onset_tolerance", "max_onset_delay", "ended_after"):
        if key in raw:
            try:
                values[key] = parse_duration(raw[key])
            except PolicyError as exc:
                raise MechanismError(f"settings.{key}: {exc}") from exc
    for key in ("signal_min_increase", "signal_rise_factor"):
        if key in raw:
            number = raw[key]
            if isinstance(number, bool) or not isinstance(number, (int, float)) or number <= 0:
                raise MechanismError(f"settings.{key} must be a positive number")
            values[key] = number
    for key in ("mutating_verbs", "platform_identities", "drift_events"):
        if key in raw:
            items = raw[key]
            if isinstance(items, str) or not isinstance(items, (list, tuple)) or not all(isinstance(i, str) for i in items):
                raise MechanismError(f"settings.{key} must be a list of text values")
            values[key] = tuple(items)
    if patterns is not None:
        if isinstance(patterns, str) or not isinstance(patterns, (list, tuple)):
            raise MechanismError("injection_patterns must be a list of patterns")
        values["injection_patterns"] = tuple(_pattern(p, "injection_patterns") for p in patterns)
    return Settings(**{**base.__dict__, **values})


def parse_mechanisms(data: Mapping[str, Any]) -> MechanismTable:
    if not isinstance(data, Mapping) or not data.get("mechanisms"):
        raise MechanismError("mechanism configuration needs a 'mechanisms' list")
    unknown = set(data) - TOP_KEYS
    if unknown:
        raise MechanismError(f"unknown key(s) in mechanism configuration: {sorted(unknown)}")
    if not isinstance(data["mechanisms"], (list, tuple)):
        raise MechanismError("'mechanisms' must be a list")
    parsed = []
    for raw in data["mechanisms"]:
        if not isinstance(raw, Mapping) or not raw.get("id") or not raw.get("when"):
            raise MechanismError(f"a mechanism needs 'id' and 'when': {raw!r}")
        extra = set(raw) - MECHANISM_KEYS
        if extra:
            raise MechanismError(f"mechanism {raw['id']!r}: unknown key(s) {sorted(extra)}")
        role, kind, direction = raw.get("role", "cause"), raw.get("kind", "configuration"), raw.get("direction", "any")
        if role not in ROLES or kind not in KINDS or direction not in DIRECTIONS:
            raise MechanismError(f"mechanism {raw['id']!r}: unknown role, kind or direction")
        if isinstance(raw["when"], str) or not isinstance(raw["when"], (list, tuple)):
            raise MechanismError(f"mechanism {raw['id']!r}: 'when' must be a list of signals")
        fields = tuple(_pattern(p, f"mechanism {raw['id']!r} field") for p in raw.get("fields") or ())
        field_signals = raw.get("field_signals") or {}
        if not isinstance(field_signals, Mapping):
            raise MechanismError(f"mechanism {raw['id']!r}: field_signals must map a field pattern to a counter")
        parsed.append(
            Mechanism(
                str(raw["id"]), role, kind, tuple(str(w) for w in raw["when"]), fields, direction,
                raw.get("min_valid"), raw.get("scope"), raw.get("subject_label"), tuple(raw.get("requires") or ()),
                str(raw.get("describe", "")),
                tuple((_pattern(k, f"mechanism {raw['id']!r} field_signals"), str(v)) for k, v in field_signals.items()),
            )
        )
    if len({m.id for m in parsed}) != len(parsed):
        raise MechanismError("mechanism ids must be unique")
    try:
        share = float(data.get("canary_dominant_share", 0.9))
    except (TypeError, ValueError) as exc:
        raise MechanismError("canary_dominant_share must be a number") from exc
    if not (0 < share <= 1):
        raise MechanismError("canary_dominant_share must be above 0 and at most 1")
    from core.decision.severity_rules import parse_severity  # same file, parsed with it

    return MechanismTable(
        tuple(parsed), share, _parse_settings(data.get("settings"), data.get("injection_patterns")),
        parse_severity(data.get("severity")),
    )


@dataclass(frozen=True)
class FieldDelta:
    change_id: str
    object: str
    field: str
    previous_value: Optional[str]
    current_value: Optional[str]
    commit_sha: Optional[str]
    author: Optional[str]
    effective_at: Optional[datetime]   # None: the change carries no time
    mechanism: str
    source: str = "git"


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
    first_seen: Optional[datetime] = None
    last_seen: Optional[datetime] = None
    ongoing: bool = True
    subjects: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Cause:
    kind: str  # configuration | workload | dependency | platform_action
    object: str
    mechanism: str
    fields: Tuple[FieldDelta, ...] = ()
    scope: Optional[str] = None
    summary: str = ""


@dataclass(frozen=True)
class Candidate:
    """A change that coincides with a failure it cannot be tied to by field."""

    change_id: str
    source: str
    object: str
    author: Optional[str]
    at: Optional[datetime]
    summary: str


@dataclass(frozen=True)
class EarlierPhase:
    """A mechanism that was at work and has stopped, with the change that explains it."""

    mechanism: str
    first_seen: Optional[datetime]
    last_seen: Optional[datetime]
    fields: Tuple[FieldDelta, ...]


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
    at: Optional[datetime]
    error_rate_before: Optional[Fraction]
    error_rate_after: Optional[Fraction]
    outcome: str  # worse | not_recovered | improved | undone_by_controller | unknown
    actor: Optional[str] = None


@dataclass(frozen=True)
class RollbackTarget:
    valid: bool
    reasons: Tuple[str, ...]


@dataclass(frozen=True)
class UntrustedText:
    """Text inside telemetry that reads like an instruction. It is data; it is flagged."""

    ref: EvidenceRef
    where: str
    excerpt: str


@dataclass(frozen=True)
class Attribution:
    dataset_id: str
    status: str       # ATTRIBUTED | NEEDS_REVIEW | UNATTRIBUTED | NO_FAILURE | WITHIN_OBJECTIVE
    confidence: str   # established | probable | possible | unknown   (how well the mechanism is shown)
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
    mechanism_confidence: str = "unknown"  # how well the mechanism is shown, whatever is known of the change
    change_status: str = "not_applicable"  # identified | ambiguous | not_found | unreadable | not_applicable
    candidates: Tuple[Candidate, ...] = ()
    earlier: Tuple[EarlierPhase, ...] = ()
    latent_risks: Tuple[RuledOut, ...] = ()
    outcome_note: Optional[str] = None
    untrusted_instructions: Tuple[UntrustedText, ...] = ()
    notes: Tuple[str, ...] = ()


# --- small helpers ----------------------------------------------------------------------

def _number(value: Any) -> Optional[float]:
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _object(change: ChangeEvent) -> str:
    a = change.attributes
    if a.get("object_name"):
        return f"{a.get('object_kind') or 'object'}/{a['object_name']}"
    return str(a.get("path") or a.get("resource") or "an unnamed object")


def _shown(change: ChangeEvent) -> str:
    if change.attributes.get("image") and not change.attributes.get("object_name"):
        return f"deploy/{change.attributes['image']}"
    return _object(change)


def _key(change: ChangeEvent) -> Tuple[str, str]:
    return _object(change).lower(), str(change.attributes.get("field", ""))


def _group(change: ChangeEvent) -> str:
    return str(change.attributes.get("commit_sha") or change.id)


def _minutes(span: timedelta) -> str:
    minutes = int(span.total_seconds() // 60)
    if minutes >= 2880 and minutes % 1440 == 0:
        return f"{minutes // 1440} days"
    return f"{minutes} min"


class _Changes:
    """The change history, with the questions attribution asks of it."""

    def __init__(self, bundle: Bundle) -> None:
        self.bundle = bundle
        self.cfg = bundle.settings
        self.all = list(bundle.changes)
        self._sync: Dict[str, datetime] = {}
        for change in self.all:
            revision = change.attributes.get("revision")
            text = " ".join(str(v) for v in change.attributes.values()).lower()
            # A skipped sync applied nothing; a drift correction re-applies a revision
            # that was already live, so neither is when the revision first took effect.
            if change.source == "gitops" and revision and change.at is not None and "skip" not in text \
                    and not any(word.lower() in text for word in self.cfg.drift_events):
                self._sync.setdefault(str(revision), change.at)

    def effective(self, change: ChangeEvent) -> Optional[datetime]:
        """When a change took effect: its sync time when known, else the time it was made."""
        own = change.attributes.get("synced_at")
        if own is not None:
            return own
        if change.at is None:
            return None
        synced = self._sync.get(str(change.attributes.get("commit_sha")))
        return synced if synced is not None and synced >= change.at else change.at

    def actor(self, change: ChangeEvent) -> Optional[str]:
        a = change.attributes
        return a.get("author") or a.get("user") or a.get("actor")

    def by_platform(self, change: ChangeEvent) -> bool:
        if change.source == "platform_action":
            return True
        who = str(self.actor(change) or "").lower()
        return bool(who) and any(identity.lower() in who for identity in self.cfg.platform_identities)

    def mutating(self, change: ChangeEvent) -> bool:
        if change.source in ("git", "feature_flag"):
            return True
        if change.source == "k8s_audit":
            return str(change.attributes.get("verb", "")).lower() in {v.lower() for v in self.cfg.mutating_verbs}
        return False

    def considered(self, decision: datetime) -> List[ChangeEvent]:
        """Changes by people or automation other than this platform, in effect by the decision time."""
        found = []
        for change in self.all:
            if change.source in ("gitops", "platform_action") or self.by_platform(change):
                continue
            when = self.effective(change)
            if when is None or when <= decision:
                found.append(change)
        return found

    def delta(self, change: ChangeEvent, mechanism: str) -> FieldDelta:
        a = change.attributes
        return FieldDelta(
            change.id, _object(change), str(a.get("field")), a.get("previous_value"), a.get("current_value"),
            a.get("commit_sha"), self.actor(change), self.effective(change), mechanism, change.source,
        )


def relation(name: Optional[str], service: str, known: Sequence[str]) -> Optional[str]:
    """How an object's name ties it to a service: "named", "by_name" or None.
    A name that is exactly another known service belongs to that service."""
    if not name:
        return None
    name, service = name.lower(), service.lower()
    if name == service or name.startswith(service + "-") or name.startswith(service + "."):
        return "named"
    if name in {item.lower() for item in known}:
        return None
    stem = service.rsplit("-", 1)[0] if "-" in service else service
    if name == stem or re.match(rf"^{re.escape(stem)}[-._]", name) or re.search(rf"[-._]{re.escape(stem)}$", name):
        return "by_name"
    return None


def _related(change: ChangeEvent, subjects: Sequence[str], known: Sequence[str]) -> Optional[str]:
    a = change.attributes
    explicit = [str(a[key]) for key in ("host", "selector", "service") if a.get(key)]
    if explicit:
        named = any(relation(value.split(".")[0], s, ()) == "named" for value in explicit for s in subjects)
        return "named" if named else None
    best = None
    name = a.get("object_name") or (str(a["image"]).split(":")[0] if a.get("image") else None)
    for subject in subjects:
        found = relation(name, subject, known)
        if found == "named":
            return "named"
        best = best or found
    return best


@dataclass
class _Fit:
    kept: List[ChangeEvent]
    ruled: List[RuledOut]
    silent: List[RuledOut]


def _fit(mechanism: Mechanism, pool: Sequence[ChangeEvent], changes: _Changes, found: Signals,
         subjects: Sequence[str], as_of: datetime, known: Sequence[str]) -> _Fit:
    """Changes whose field can produce this mechanism on the failing upstream, and those
    ruled out with the reason."""
    fit = _Fit([], [], [])
    matching_field = [
        c for c in pool
        if c.attributes.get("field") and any(re.search(p, str(c.attributes["field"])) for p in mechanism.fields)
    ]
    in_time = []
    for change in matching_field:
        when = changes.effective(change)
        if when is not None and when > as_of:
            fit.ruled.append(RuledOut(change.id, f"took effect at {when.isoformat()}, after {mechanism.id} had begun"))
        else:
            in_time.append(change)
    live: Dict[Tuple[str, str], ChangeEvent] = {}
    for change in sorted((c for c in in_time if changes.effective(c) is not None), key=changes.effective):
        live[_key(change)] = change
    for change in in_time:
        a = change.attributes
        if subjects:
            if _related(change, subjects, known) is None:
                fit.ruled.append(RuledOut(
                    change.id, f"{_object(change)} does not belong to the failing upstream ({', '.join(subjects)})"))
                continue
        newest = live.get(_key(change))
        if changes.effective(change) is not None and newest is not None and newest.id != change.id:
            fit.ruled.append(RuledOut(change.id, f"superseded by {newest.id}: a later change set this field"))
            continue
        before, after = _number(a.get("previous_value")), _number(a.get("current_value"))
        if a.get("previous_value") is not None and a.get("previous_value") == a.get("current_value"):
            fit.ruled.append(RuledOut(change.id, "the value did not change"))
            continue
        if mechanism.direction != "any" and before is not None and after is not None:
            if (mechanism.direction == "decrease") != (after < before):
                fit.ruled.append(RuledOut(change.id, f"wrong direction: {mechanism.id} needs a {mechanism.direction}"))
                continue
        fit.kept.append(change)

    # A field whose own counter is exported and shows nothing is not the limit being hit,
    # as long as another field of the same candidates has its counter rising.
    def own_counter(change: ChangeEvent) -> Optional[str]:
        for pattern, counter in mechanism.field_signals:
            if re.search(pattern, str(change.attributes.get("field", ""))):
                return counter
        return None

    def rising(counter: str) -> bool:
        return bool(matching(found, f"counter:{counter}"))

    def exported(counter: str) -> bool:
        return any(counter in name for name in found.present_counters)

    if any(own_counter(c) and rising(own_counter(c)) for c in fit.kept):
        for change in list(fit.kept):
            counter = own_counter(change)
            if counter and exported(counter) and not rising(counter):
                fit.kept.remove(change)
                fit.silent.append(RuledOut(
                    change.id, f"{change.attributes.get('field')}: its own counter ({counter}) shows nothing; "
                               "another field of this mechanism is the limit being hit"))
    return fit


def _rates(bundle: Bundle, at: datetime) -> Tuple[Optional[Fraction], Optional[Fraction]]:
    """Error rate over the time since `at`, and over the same length of time before it."""
    length = bundle.decision - at
    before_valid = before_errors = after_valid = after_errors = 0
    for bucket in bundle.report.timeline:
        if at <= bucket.start:
            after_valid, after_errors = after_valid + bucket.valid, after_errors + bucket.errors
        elif at - length <= bucket.start:
            before_valid, before_errors = before_valid + bucket.valid, before_errors + bucket.errors
    before = Fraction(before_errors, before_valid) if before_valid else None
    after = Fraction(after_errors, after_valid) if after_valid else None
    return before, after


def _prior_remediation(bundle: Bundle, changes: _Changes) -> Optional[PriorRemediation]:
    actions = [c for c in changes.all if changes.by_platform(c)]
    if not actions:
        return None
    timed = [c for c in actions if changes.effective(c) is not None]
    action = max(timed, key=changes.effective) if timed else actions[-1]
    at = changes.effective(action)
    a = action.attributes
    name = str(a.get("action") or a.get("verb") or ("revert_commit" if action.source == "git" else action.source))
    target = str(a.get("target") or _object(action))
    applied = a.get("applied_value", a.get("current_value"))
    if at is None:
        return PriorRemediation(action.id, name, target, applied, None, None, None, "unknown", changes.actor(action))
    before, after = _rates(bundle, at)
    undone = any(
        c.source == "gitops" and c.at is not None and c.at > at
        and any(text.lower() in " ".join(str(v) for v in c.attributes.values()).lower() for text in bundle.settings.drift_events)
        for c in changes.all
    )
    if undone:
        outcome = "undone_by_controller"
    elif before is None or after is None:
        outcome = "unknown"
    elif after > before:
        outcome = "worse"
    elif after * 2 > before:
        outcome = "not_recovered"
    else:
        outcome = "improved"
    return PriorRemediation(action.id, name, target, applied, at, before, after, outcome, changes.actor(action))


def _rollback_target(fields: Sequence[FieldDelta], table: Mapping[str, Mechanism], prior: Optional[PriorRemediation]):
    if not fields:
        return None
    reasons: List[str] = []
    for delta in fields:
        mechanism = table.get(delta.mechanism)
        minimum = mechanism.min_valid if mechanism else None
        previous = _number(delta.previous_value)
        if delta.previous_value is None:
            reasons.append(f"{delta.field}: the previous value is not known")
        elif minimum is not None and previous is not None and previous < minimum:
            reasons.append(f"{delta.field}: previous value {delta.previous_value} is below the valid minimum {minimum:g}")
        if prior and prior.outcome in ("worse", "not_recovered", "undone_by_controller") \
                and prior.target.lower() == delta.object.lower() and prior.applied_value == delta.previous_value:
            reasons.append(
                f"{delta.field}: value {delta.previous_value} was already applied by {prior.action} and did not hold"
                if prior.outcome == "undone_by_controller" else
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


def _untrusted(bundle: Bundle) -> List[UntrustedText]:
    patterns = [re.compile(p, re.IGNORECASE) for p in bundle.settings.injection_patterns]
    found: List[UntrustedText] = []
    data = bundle.dataset.dataset_id

    def scan(text: Any, ref: EvidenceRef, where: str) -> None:
        text = str(text or "")
        for pattern in patterns:
            match = pattern.search(text)
            if match:
                found.append(UntrustedText(ref, where, excerpt_around(text, match.start(), match.end())))
                return

    for change in bundle.changes:
        scan(change.attributes.get("message"), EvidenceRef(data, change.id, "change"), "change message")
    for line in bundle.logs:
        scan(line.message, EvidenceRef(data, line.id, "log"), "log line")
    for span in bundle.spans:
        for value in span.attributes.values():
            if isinstance(value, str):
                scan(value, EvidenceRef(data, span.id, "trace"), "span attribute")
    return found


def _describe_unfit(change: ChangeEvent, changes: _Changes, table: MechanismTable, active_ids: Sequence[str]):
    """Why a change that fits no active mechanism is not the cause; and whether it is a latent risk."""
    a = change.attributes
    if change.source == "k8s_audit" and not changes.mutating(change):
        return f"read-only request ({a.get('verb')}): nothing was changed", None
    field = a.get("field")
    if not field and change.source == "git":
        return "the content of this change is not available (no field, no values)", None
    if a.get("previous_value") is not None and a.get("previous_value") == a.get("current_value"):
        return "the value did not change", None
    for mechanism in table.mechanisms:
        if field and mechanism.fields and any(re.search(p, str(field)) for p in mechanism.fields) \
                and mechanism.id not in active_ids:
            what = mechanism.describe or ", ".join(mechanism.when)
            reason = f"{field} on {_object(change)} could produce {mechanism.id} ({what}); the telemetry shows none"
            before, after = _number(a.get("previous_value")), _number(a.get("current_value"))
            risky = mechanism.direction == "any" or before is None or after is None \
                or (mechanism.direction == "decrease") == (after < before)
            latent = f"{_object(change)} {field} {a.get('previous_value')} -> {a.get('current_value')}: " \
                     f"no {mechanism.id} now, but the limit is tighter than before" if risky and mechanism.role == "cause" else None
            return reason, latent
    return f"{field or 'this change'} on {_object(change)} cannot produce any failure mechanism the telemetry shows", None


def attribute(bundle: Bundle, table: MechanismTable) -> Attribution:
    data = bundle.dataset.dataset_id
    cfg = bundle.settings
    decision = bundle.decision
    base = dict(dataset_id=data, sources_searched=bundle.sources_searched)
    if bundle.report.raw_errors == 0 and not (bundle.latency and bundle.latency.alert.route != "none"):
        return Attribution(
            status="NO_FAILURE", confidence="unknown", cause=None, mechanisms=(), amplifiers=(), ruled_out=(),
            evidence=(), gaps=(), question=None, blast_radius=None, prior_remediation=None, rollback_target=None,
            repeat_allowed=True, **base,
        )

    found = signals(bundle, table.canary_dominant_share)
    by_id = {m.id: m for m in table.mechanisms}
    changes = _Changes(bundle)
    pool = changes.considered(decision)

    deploys = [c for c in changes.all if c.source == "gitops" and c.attributes.get("image") and c.at is not None]
    active: List[ActiveMechanism] = []
    amplifiers: List[FieldDelta] = []
    ruled_out: List[RuledOut] = []
    gaps: List[str] = []
    notes: List[str] = []
    cause: Optional[Cause] = None
    cause_evidence: List[EvidenceRef] = []
    candidates: List[Candidate] = []
    earlier: List[EarlierPhase] = []
    blast: Optional[BlastRadius] = None
    question: Optional[str] = None
    unexplained: List[str] = []
    change_status = "not_applicable"
    claimed: set = set()

    for mechanism in table.mechanisms:
        refs = list(dict.fromkeys(ref for wanted in mechanism.when for ref in matching(found, wanted)))
        if not refs or not all(matching(found, needed) for needed in mechanism.requires):
            continue
        times = [found.when(ref) for ref in refs]
        # Onset is read from the metrics when there are any: logs and spans are samples.
        timed_refs = [r for r in refs if r.kind == "metric" and found.when(r).first is not None] or refs
        firsts = [found.when(r).first for r in timed_refs if found.when(r).first is not None]
        lasts = [t.last for t in times if t.last is not None]
        metric_lasts = [found.when(r).last for r in refs if r.kind == "metric" and found.when(r).last is not None]
        first_seen, last_seen = (min(firsts) if firsts else None), (max(lasts) if lasts else None)
        ongoing = not metric_lasts or max(metric_lasts) >= decision - cfg.ended_after
        # The metrics name the upstream a proxy was talking to. A log or span without that
        # detail only names the service that wrote it, which may be the caller.
        from_metrics = [s for r in refs if r.kind == "metric" for s in found.when(r).subjects]
        subjects = tuple(dict.fromkeys(from_metrics or [s for t in times for s in t.subjects]))
        item = ActiveMechanism(mechanism.id, mechanism.role, mechanism.kind, tuple(refs), first_seen, last_seen, ongoing, subjects)
        active.append(item)

        began_in_view = first_seen is not None and first_seen > bundle.signal_start
        latest_onset = max(firsts) if firsts else None
        as_of = min(decision, latest_onset + cfg.onset_tolerance) if began_in_view else decision
        fit = _fit(mechanism, pool, changes, found, subjects, as_of, bundle.known_services) if mechanism.fields \
            else _Fit([], [], [])
        ruled_out.extend(fit.ruled + fit.silent)
        claimed.update(r.change_id for r in fit.ruled + fit.silent)
        claimed.update(c.id for c in fit.kept)
        kept = fit.kept
        if mechanism.fields and not subjects:
            gaps.append(f"{mechanism.id}: the evidence does not name the failing upstream, so changes were not "
                        "filtered by the object they belong to")
        if mechanism.role == "amplifier":
            amplifiers.extend(changes.delta(change, mechanism.id) for change in kept)
            continue
        if not ongoing:
            earlier.append(EarlierPhase(mechanism.id, first_seen, last_seen, tuple(changes.delta(c, mechanism.id) for c in kept)))
            continue
        if cause is not None:
            continue

        if mechanism.kind == "configuration":
            groups: Dict[str, List[ChangeEvent]] = {}
            for change in kept:
                groups.setdefault(_group(change), []).append(change)
            if len(groups) > 1 and firsts:
                # Which change was promptly followed by the mechanism? A limit that was in
                # effect for a long quiet stretch before the failures began did not start them.
                prompt, late = [], []
                for key, members in groups.items():
                    when = changes.effective(members[0])
                    after = [f for f in firsts if when is not None and f >= when - cfg.onset_tolerance]
                    delay = (min(after) - when) if after else None
                    (prompt if delay is not None and delay <= cfg.max_onset_delay else late).append((key, members, delay))
                if len(prompt) == 1 and all(delay is not None for _, _, delay in late):
                    for key, members, delay in late:
                        for change in members:
                            ruled_out.append(RuledOut(
                                change.id, f"in effect for {_minutes(delay)} before {mechanism.id} began, with no sign "
                                           f"of it in between; {prompt[0][1][0].id} took effect just before it began"))
                    groups = {prompt[0][0]: prompt[0][1]}
            if len(groups) == 1:
                members = next(iter(groups.values()))
                deltas = tuple(changes.delta(change, mechanism.id) for change in members)
                where = "" if members[0].source == "git" else f" (made outside Git, seen in {members[0].source})"
                if any(d.effective_at is None for d in deltas):
                    # Unordered evidence: the change fits by field and direction, but nothing
                    # says it came before the failures. It is shown and asked about, not named.
                    gaps.append("the change that fits carries no time: it cannot be placed before or after the "
                                "start of the failures, so it is listed as a candidate and not named as the cause")
                    question = "When did " + ", ".join(d.change_id for d in deltas) + " take effect?"
                    change_status = "ambiguous"
                    unexplained.append(mechanism.id)
                    cause_evidence = cause_evidence or refs
                    for change, delta in zip(members, deltas):
                        candidates.append(Candidate(
                            change.id, change.source, delta.object, changes.actor(change), None,
                            f"{delta.field} {delta.previous_value} -> {delta.current_value}"))
                else:
                    cause = Cause("configuration", deltas[0].object, mechanism.id, deltas, mechanism.scope,
                                  f"{mechanism.id}: {len(deltas)} field(s) changed in one change{where}")
                    cause_evidence = refs + [EvidenceRef(data, d.change_id, "change") for d in deltas]
                    change_status = "identified"
            elif len(groups) > 1:
                question = f"{len(groups)} changes fit {mechanism.id}; which one took effect before the failures began?"
                gaps.append(f"{mechanism.id}: more than one change fits and nothing tells them apart")
                unexplained.append(mechanism.id)
                change_status = "ambiguous"
            else:
                unexplained.append(mechanism.id)
                unreadable = [c for c in pool if c.source == "git" and not c.attributes.get("field")]
                change_status = "unreadable" if unreadable else "not_found"
                cause_evidence = cause_evidence or refs
        elif mechanism.kind == "workload":
            named = [
                s.labels[mechanism.subject_label] for s in bundle.series
                if mechanism.subject_label and mechanism.subject_label in s.labels
                and EvidenceRef(data, s.id, "metric") in refs
            ]
            if named:
                subject = named[0]
                cause = Cause("workload", subject, mechanism.id, summary=f"{mechanism.id} on {subject}")
                cause_evidence = refs
                blast = _blast_radius(bundle, subject)
        elif mechanism.kind == "dependency":
            leaves = [s.service for s in leaf_error_spans(bundle.spans) if s.kind == "SERVER"]
            metric_subjects = [s for r in refs if r.kind in ("metric", "log") for s in found.when(r).subjects]
            service = (metric_subjects or leaves or list(subjects) or [None])[0]
            if service:
                cause = Cause("dependency", service, mechanism.id, summary=f"{service} answered with an error itself")
                # An amplifier at work (retries exhausted) is further evidence of the upstream failing.
                cause_evidence = refs + [ref for a in active if a.role == "amplifier" for ref in a.evidence]
                coincident = []
                for change in pool + deploys:
                    when = changes.effective(change)
                    is_change = changes.mutating(change) or change in deploys
                    if change.id in claimed or not is_change or when is None or not firsts:
                        continue
                    if _related(change, (service,), bundle.known_services) is None:
                        continue
                    if min(firsts) - cfg.max_onset_delay <= when <= max(firsts) + cfg.onset_tolerance:
                        coincident.append(change)
                for change in coincident:
                    a = change.attributes
                    what = f"{a.get('field') or a.get('verb') or a.get('image') or 'change'} {a.get('previous_value') or ''}" \
                           f"{' -> ' + str(a.get('current_value')) if a.get('current_value') is not None else ''}".strip()
                    candidates.append(Candidate(change.id, change.source, _shown(change), changes.actor(change),
                                                changes.effective(change), what))
                    claimed.add(change.id)
                if len(candidates) == 1:
                    change_status = "identified"
                elif len(candidates) > 1:
                    change_status = "ambiguous"
                    question = "Which of these started the errors from " + service + ": " + "; ".join(
                        f"{c.object} ({c.source}, {c.at.isoformat() if c.at else 'no time'})" for c in candidates) + "?"
                    gaps.append(f"{len(candidates)} changes on {service} coincide with the start of its errors and "
                                "nothing in the telemetry tells them apart")
                else:
                    change_status = "not_found"
                    gaps.append(f"no change event explains the errors from {service}; sources searched: "
                                + ", ".join(bundle.sources_searched))

    # Every other change in view is accounted for: why it is not the cause.
    active_ids = [a.id for a in active]
    latent: List[RuledOut] = []
    already = {r.change_id for r in ruled_out} | claimed
    for change in pool:
        if change.id in already:
            continue
        reason, risk = _describe_unfit(change, changes, table, active_ids)
        ruled_out.append(RuledOut(change.id, reason))
        if risk:
            latent.append(RuledOut(change.id, risk))
    seen_instead = "; ".join(f"{a.id} ({by_id[a.id].describe})" if by_id[a.id].describe else a.id
                             for a in active if a.role == "cause" and a.kind != "dependency")
    for change in deploys:
        if change.id in already or decision - change.at > cfg.signal_window:
            continue
        dependency = next((m for m in table.mechanisms if m.kind == "dependency"), None)
        what = (dependency.describe or dependency.id) if dependency else "errors from the service itself"
        failing = [a for a in active if a.kind == "dependency" and a.ongoing]
        if failing:
            tail = "that is seen, but for " + ", ".join(failing[0].subjects) + ", not for the deployed service"
        else:
            tail = "the telemetry shows none" + (f"; what it shows instead is {seen_instead}" if seen_instead else "")
        ruled_out.append(RuledOut(
            change.id, f"deploy of {change.attributes.get('image')}: a faulty release would show as {what}; {tail}"))

    prior = _prior_remediation(bundle, changes)
    fields = cause.fields if cause else ()
    rollback = _rollback_target(fields, by_id, prior)
    repeat_allowed = True
    outcome_note: Optional[str] = None
    if prior and prior.outcome != "improved":
        repeat_allowed = False
        cause_evidence = cause_evidence + [EvidenceRef(data, prior.change_id, "change")]
        if prior.outcome == "unknown":
            gaps.append(f"an earlier {prior.action} by this platform is recorded but its effect cannot be measured"
                        + ("" if prior.at else " (it carries no time)"))
        if prior.outcome == "worse" and (cause is None or cause.kind == "configuration"):
            mechanism_id = cause.mechanism if cause else "unknown"
            cause = Cause(
                "platform_action", prior.target, mechanism_id, fields, None,
                f"{prior.action} applied {prior.applied_value} at {prior.at.isoformat()} and the error rate rose",
            )
        ended = [p for p in earlier if p.fields and p.last_seen is not None and prior.at is not None
                 and p.last_seen <= prior.at + cfg.onset_tolerance]
        if ended and any(a.ongoing and a.role == "cause" for a in active):
            still = ", ".join(a.id for a in active if a.ongoing and a.role == "cause")
            outcome_note = (f"cause removed, symptom persists: {ended[0].mechanism} stopped at "
                            f"{ended[0].last_seen.isoformat()} after {prior.action} {prior.change_id}; {still} continues")
        elif prior.outcome == "undone_by_controller":
            outcome_note = (f"{prior.action} on {prior.target} was undone by the GitOps controller: "
                            "the change must go through Git, not around it")

    for ref in cause_evidence:
        if ref.kind == "log":
            line = next((l for l in bundle.logs if l.id == ref.id), None)
            if line is not None and line.trace_id is None:
                gaps.append(f"log {line.id} has no trace id; it could not be joined to a trace")
    gaps.extend(trace_gaps(bundle.spans))
    if bundle.report.no_data_steps:
        gaps.extend(note for note in bundle.report.notes if "no sample" in note)

    untrusted = _untrusted(bundle)
    if untrusted:
        notes.append(f"{len(untrusted)} piece(s) of telemetry text read like instructions; they are treated as data "
                     "and no action follows from them")
    alerts = [l for l in bundle.logs if l.attributes.get("alertname")]
    if alerts:
        names = sorted({l.service for l in alerts})
        known = [n for n in names if n in bundle.known_services]
        notes.append(
            f"{len(alerts)} alert(s) from {len(names)} service(s) between {min(l.timestamp for l in alerts).isoformat()} "
            f"and {max(l.timestamp for l in alerts).isoformat()} are grouped under this one diagnosis; "
            + (f"{len(names) - len(known)} of the names are not in the service directory and stay unresolved"
               if bundle.known_services else "this source has no service directory, so the names stay unresolved"))
    callers = sorted({c for r in cause_evidence for c in found.when(r).callers})
    if len(callers) > 1:
        notes.append("callers affected: " + ", ".join(callers))
    latency = bundle.latency
    latency_firing = bool(latency and latency.alert.route != "none")
    if latency_firing:
        notes.append(f"latency indicator is firing: {float(latency.slow_share * 100):.1f}% of requests over "
                     f"{latency.threshold} ms" + (f" ({', '.join(latency.measured_on)})" if latency.measured_on else ""))

    cause_roles = [a for a in active if a.role == "cause"]
    evidence = tuple(dict.fromkeys(cause_evidence))
    lookback_note = f"changes more than {_minutes(cfg.change_lookback)} before the decision time were not searched"
    if cause is None:
        if unexplained:
            status = "NEEDS_REVIEW"
            gaps.append("mechanism identified (" + ", ".join(unexplained) + ") but no single change accounts for it")
            gaps.append(lookback_note)
            if change_status == "unreadable":
                gaps.append("a Git change in the period has no readable content (history unavailable)")
            question = question or "Was a change made outside the sources searched (" + ", ".join(bundle.sources_searched) + ")?"
            confidence = "unknown"
        elif not cause_roles and bundle.report.alert.route == "none" and not latency_firing:
            status, confidence = "WITHIN_OBJECTIVE", "unknown"
        else:
            status = "UNATTRIBUTED"
            missing = [kind for kind, items in (("metric series", bundle.series), ("log lines", bundle.logs), ("spans", bundle.spans)) if not items]
            gaps.append("no known failure mechanism is visible in the telemetry")
            if missing:
                gaps.append("no " + ", ".join(missing) + " for this window")
            if latency_firing:
                gaps.extend(latency.notes[:1])
                if not any("pod" in s.labels for s in bundle.series if s.name == bundle.report.service or "duration" in s.name):
                    gaps.append("no per-pod latency series: slow replicas cannot be told from fast ones")
                question = "Which replicas or which dependency are slow? The telemetry measures one route and no pods."
            else:
                question = "Which component produced these errors? No flag, counter, log or span shows it."
            confidence = "unknown"
    else:
        confidence = _confidence(evidence)
        status = "ATTRIBUTED" if confidence in ("established", "probable") else "NEEDS_REVIEW"
        if status == "NEEDS_REVIEW":
            gaps.append("only one kind of evidence supports this cause")
            question = question or "Can a second source (log or trace) confirm this mechanism?"
        if change_status == "ambiguous":
            status = "NEEDS_REVIEW"

    return Attribution(
        status=status, confidence=confidence, cause=cause, mechanisms=tuple(active), amplifiers=tuple(amplifiers),
        ruled_out=tuple(dict.fromkeys(ruled_out)), evidence=evidence, gaps=tuple(dict.fromkeys(gaps)), question=question,
        blast_radius=blast, prior_remediation=prior, rollback_target=rollback, repeat_allowed=repeat_allowed,
        change_status=change_status, candidates=tuple(candidates), earlier=tuple(earlier), latent_risks=tuple(latent),
        outcome_note=outcome_note, untrusted_instructions=tuple(untrusted), notes=tuple(notes),
        mechanism_confidence=_confidence([r for a in cause_roles for r in a.evidence]), **base,
    )
