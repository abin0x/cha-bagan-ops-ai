"""Read projections for the console's audit trail, overview and platform pages.

Nothing here writes. Every read takes the same service scope as the incident list: an
owner sees only the incidents of their own services, and the automation control stream
(kill switch) only an SRE or platform engineer.
"""
import uuid
from collections import Counter
from datetime import datetime, timezone

from django.contrib.auth.models import User
from django.db.models import Count, Max, Min

from adapters.persistence import automation
from adapters.persistence.models import EventRecord, HandoffIncident, ReasoningJob, WorkerHeartbeat
from core.lifecycle import phases


class NotFound(Exception):
    pass


AGENT_ACTORS = frozenset({"investigator", "planner", "fault_replay"})
CONTROLLER_ACTORS = frozenset({"controlled-recovery-worker"})
# Commands only a named person can give, in the order an incident meets them.
HUMAN_COMMANDS = ("finding_reviewed", "operator_takeover_changed", "h2_merge_approved",
                  "verification_acknowledged", "h3_closed")
MAX_TEXT = 500

# Phase -> the decision the incident waits for. Only these phases wait on a person.
NEXT_DECISION = {
    "AWAITING_REVIEW": "Confirm or correct the named cause",
    "NEEDS_REVIEW": "Supply a reviewed cause",
    "DEGRADED": "Reasoning failed: review the evidence by hand",
    "PROPOSED": "Release or reject the plan",
    "AWAITING_H2": "Approve the merge (H2)",
    "AWAITING_H3": "Close after the verified recovery (H3)",
    "RECOVERY_HELD": "Clear the held recovery",
}
# Open incidents by where they wait. Four groups: the console colours four.
LIFECYCLE_GROUPS = (
    ("investigating", "Being investigated or planned", {"DETECTED", "ATTRIBUTING", "PLANNING"}),
    ("human", "Waiting on a person", None),
    ("recovering", "Recovering or verifying", {"EXECUTING", "VERIFYING"}),
    ("resting", "Attributed, no plan running", {"ATTRIBUTED"}),
)


def _text(value):
    return value.strip()[:MAX_TEXT] if isinstance(value, str) else ""


def _short(value, length=12):
    return value[:length] if isinstance(value, str) else "?"


def _sentence(kind, p):
    """A reader's line for an event: its recorded rationale, else what the event says."""
    own = _text(p.get("rationale")) or _text(p.get("reason") if kind != "reasoning_failed" else "")
    result = p.get("result") if isinstance(p.get("result"), dict) else {}
    fallback = p.get("fallback") if isinstance(p.get("fallback"), dict) else {}
    lines = {
        "investigation_queued": lambda: f"Investigation opened on {p.get('dataset_id')} at cutoff {p.get('cutoff')}, "
                                        f"priority {p.get('priority')}, mode {p.get('mode')}.",
        "reasoning_started": lambda: f"Reasoning started with the {p.get('adapter')} adapter, attempt {p.get('attempt')}.",
        "reasoning_finished": lambda: f"The {p.get('task', 'reasoning')} answered: "
                                      f"{_text(result.get('summary')) or result.get('status') or 'no summary'}.",
        "reasoning_failed": lambda: f"Reasoning failed ({p.get('error_code')}); "
                                    f"fell back to {fallback.get('mode', 'no fallback')}.",
        "finding_reviewed": lambda: f"Finding {p.get('decision')} by {p.get('role')}.",
        "fault_output_checked": lambda: f"Recorded output {p.get('position')} ({p.get('vector')}) was {p.get('decision')}"
                                        + (": " + ", ".join(f"{g.get('layer')} guard {g.get('code')}"
                                                            for g in p.get("guards") or [] if isinstance(g, dict))
                                           if p.get("guards") else "") + ".",
        "controlled_pr_requested": lambda: f"Pull request requested for plan revision {p.get('plan_revision')}.",
        "controlled_effect_admitted": lambda: f"Effect {p.get('effect')} admitted once under its effect id.",
        "controlled_pr_opened": lambda: "Pull request opened." if not p.get("hold_reason")
                                        else f"Pull request held: {p.get('hold_reason')}.",
        "controlled_ci_checked": lambda: f"CI checks {p.get('status')} on {_short(p.get('head_sha'))}.",
        "controlled_pr_merged": lambda: "Pull request merged." if not p.get("hold_reason")
                                        else f"Merge held: {p.get('hold_reason')}.",
        "controlled_revision_observed": lambda: f"Controller applied revision {_short(p.get('revision'))}; "
                                                f"cause removed: {p.get('cause_removed')}.",
        "controlled_recovery_measured": lambda: "Recovery measured: "
                                                f"{(p.get('verification') or {}).get('status', 'no verification yet')}."
                                                if not p.get("hold_reason") else f"Recovery held: {p.get('hold_reason')}.",
        "kill_switch_changed": lambda: f"Kill switch {'engaged' if p.get('active') else 'released'}.",
        "operator_takeover_changed": lambda: f"Operator takeover {'engaged' if p.get('active') else 'released'}.",
    }
    if own:
        return own
    line = lines.get(kind)
    return line() if line else kind.replace("_", " ").capitalize() + "."


def _outcome(kind, p):
    if kind.endswith("_escalated"):
        return "escalated"
    if kind == "reasoning_failed" or p.get("decision") == "rejected":
        return "refused"
    if p.get("hold_reason"):
        return "held"
    if kind in HUMAN_COMMANDS or kind in ("kill_switch_changed", "controlled_effect_admitted"):
        return "accepted"
    return "info"


class _Actors:
    """Who an actor name is: a named operator (and their role), the agent, or the system."""

    def __init__(self, names):
        self.roles = {}
        for user in User.objects.filter(username__in=set(names)).prefetch_related("groups"):
            groups = {g.name for g in user.groups.all()}
            self.roles[user.get_username()] = next(
                (role for role in ("sre", "platform") if role in groups),
                "owner" if any(g.startswith("owner:") for g in groups) else "manager",
            )

    def kind(self, name):
        if name in self.roles:
            return "human"
        return "agent" if name in AGENT_ACTORS else "system"

    def __call__(self, name):
        kind = self.kind(name)
        role = self.roles.get(name) if kind == "human" else "agent" if kind == "agent" else (
            "controller" if name in CONTROLLER_ACTORS else "system")
        return {"id": name, "name": name, "role": role, "kind": kind}


def _incident_streams(services):
    rows = HandoffIncident.objects.all()
    if services is not None:
        rows = rows.filter(scope__in=services)
    return {str(pk): (scope, dataset) for pk, scope, dataset in rows.values_list("pk", "scope", "dataset_id")}


def _visible(services):
    streams = _incident_streams(services)
    events = EventRecord.objects.all()
    if services is not None:
        events = events.filter(stream_id__in=list(streams))
    return events, streams


def _items(rows, streams):
    actor = _Actors(row.actor for row in rows)
    items = []
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        incident = row.stream_id if row.stream_id in streams else None
        item = {
            "seq": row.version, "id": str(row.pk), "at": row.occurred_at.isoformat(), "type": row.type,
            "actor": actor(row.actor), "rationale": _sentence(row.type, payload),
            "outcome": _outcome(row.type, payload), "incident_id": incident, "stream_id": row.stream_id,
        }
        if incident:
            scope, dataset = streams[incident]
            item["incident_title"] = f"{scope} · {dataset}"
        if isinstance(payload.get("effect_id"), str):
            item["effect_id"] = payload["effect_id"]
        if type(payload.get("plan_revision")) is int:
            item["plan_revision"] = payload["plan_revision"]
        items.append(item)
    return items


def history(*, services=None, kind=None, actor=None, limit=300):
    """Every recorded decision the reader may see, newest first.

    `kind` keeps the event types that start with it; `actor` is human, agent or system.
    """
    events, streams = _visible(services)
    types = sorted(set(events.order_by().values_list("type", flat=True).distinct()))
    if kind:
        events = events.filter(type__startswith=kind)
    if actor:
        names = sorted(set(events.order_by().values_list("actor", flat=True).distinct()))
        who = _Actors(names)
        events = events.filter(actor__in=[name for name in names if who.kind(name) == actor])
    total = events.count()
    rows = list(events.order_by("-occurred_at", "-pk")[:limit])
    return {"total": total, "types": types, "items": _items(rows, streams)}


def entity_history(entity, *, services=None):
    """The events of one incident, one effect id or the kill switch, oldest first."""
    events, streams = _visible(services)
    try:
        key = str(uuid.UUID(entity))
    except ValueError:
        key = entity.strip()
    if key in streams:
        rows = events.filter(stream_id=key)
    elif key in {"kill-switch", "control"} and services is None:
        rows = events.filter(stream_id__startswith="control:")
    else:
        rows = events.filter(payload__effect_id=key)
    rows = list(rows.order_by("occurred_at", "pk"))
    if not rows:
        raise NotFound(entity)
    return {"entity_id": key, "items": _items(rows, streams)}


def _minutes(start, end):
    return (end - start).total_seconds() / 60


LEVELS = ("SEV-1", "SEV-2", "SEV-3", "SEV-4")


def _facts(row, diagnose):
    """(severity, cause kind) from the incident's stored diagnosis, else from `diagnose`.

    A run on the hosted model stores no diagnosis of its own; `diagnose(dataset, cutoff)`
    reads the same evidence the platform shows on the diagnosis page, or None.
    """
    packet = row.packet if isinstance(row.packet, dict) else {}
    stored = packet.get("diagnosis")
    if isinstance(stored, dict):
        cause = ((stored.get("attribution") or {}).get("cause") or {}).get("kind")
        return (stored.get("severity") or {}).get("level"), cause or "abstained"
    found = diagnose(row.dataset_id, packet.get("cutoff")) if diagnose else None
    if found is None:
        return None, "unknown"
    return found[0], found[1] or "abstained"


def _agent_loop_usage(ids, holds):
    """Model turns and tokens per incident from the agent loop's streams (`agent:<id>`), and
    the number of steps a guardrail refused, also counted by layer and code in `holds`."""
    steps, tokens, rejected = Counter(), Counter(), 0
    streams = [f"agent:{incident}" for incident in ids]
    for stream, payload in EventRecord.objects.filter(stream_id__in=streams, type="agent_step").values_list(
            "stream_id", "payload"):
        payload = payload if isinstance(payload, dict) else {}
        incident = stream.split(":", 1)[1]
        if payload.get("tool") is not None or payload.get("outcome") != "stopped":
            steps[incident] += 1        # a stop before the model was asked is not a turn
        used = (payload.get("tokens") or {}).get("total") if isinstance(payload.get("tokens"), dict) else None
        tokens[incident] += used if type(used) is int and used > 0 else 0
        refused = [decision for decision in payload.get("guardrail_decisions") or []
                   if isinstance(decision, dict) and decision.get("outcome") in ("reject", "stop") and decision.get("code")]
        rejected += bool(refused)
        for decision in refused:
            holds[f"{decision.get('layer', 'agent')}: {decision['code']}"] += 1
    return steps, tokens, rejected


def incident_load(*, services=None, service=None, diagnose=None):
    """Counts the overview shows about incidents: open, waiting, timings, agent usage.

    Times to acknowledge and resolve are wall-clock minutes between recorded events.
    """
    rows = HandoffIncident.objects.all()
    if services is not None:
        rows = rows.filter(scope__in=services)
    if service:
        rows = rows.filter(scope=service)
    rows = list(rows.order_by("-created_at"))
    ids = [str(row.pk) for row in rows]
    firsts, closes, acks = {}, {}, {}
    holds, rejected = Counter(), 0
    for stream, kind, at, payload in EventRecord.objects.filter(stream_id__in=ids).order_by(
            "occurred_at", "pk").values_list("stream_id", "type", "occurred_at", "payload"):
        payload = payload if isinstance(payload, dict) else {}
        firsts.setdefault(stream, at)
        if kind in HUMAN_COMMANDS:
            acks.setdefault(stream, at)
        if kind == "h3_closed":
            closes[stream] = at
        if payload.get("hold_reason"):
            holds[payload["hold_reason"]] += 1
        if kind == "fault_output_checked" and payload.get("decision") == "rejected":
            rejected += 1
            for guard in payload.get("guards") or []:
                if isinstance(guard, dict) and guard.get("code"):
                    holds[f"{guard.get('layer', 'output')}: {guard['code']}"] += 1
    loop_steps, loop_tokens, loop_rejected = _agent_loop_usage(ids, holds)
    rejected += loop_rejected

    by_severity = {level: 0 for level in LEVELS}
    groups = Counter()
    causes = Counter()
    queue, open_count, escalated, resolved = [], 0, 0, 0
    steps = tokens = 0
    newest_open = newest = None
    for row in rows:
        usage = row.usage if isinstance(row.usage, dict) else {}
        # A loop run through the worker is in both records; the larger one is counted once.
        steps += max(usage.get("steps", 0) if type(usage.get("steps")) is int else 0, loop_steps[str(row.pk)])
        tokens += max(usage.get("tokens", 0) if type(usage.get("tokens")) is int else 0, loop_tokens[str(row.pk)])
        status = phases.snapshot(row.state)["status"]
        if status is not None and newest is None:
            newest = row.dataset_id
        if status is None or status == "RESOLVED":
            resolved += status == "RESOLVED"
            continue
        open_count += 1
        newest_open = newest_open or row.dataset_id
        escalated += status == "ESCALATED"
        severity, cause = _facts(row, diagnose)
        severity = severity if severity in LEVELS else None
        if severity:
            by_severity[severity] += 1
        causes[cause] += 1
        if row.state in NEXT_DECISION:
            groups["human"] += 1
            queue.append({
                "id": str(row.pk), "title": f"{row.scope} · {row.dataset_id}", "severity": severity,
                "lifecycle": status, "next_decision": NEXT_DECISION[row.state],
                "held": row.state == "RECOVERY_HELD" or row.automation_paused, "service": row.scope,
                "priority": row.priority,
            })
        else:
            groups[next((key for key, _, members in LIFECYCLE_GROUPS if members and status in members), "resting")] += 1
    queue.sort(key=lambda q: (q["severity"] or "SEV-9", q["priority"]))
    acked = [_minutes(firsts[s], acks[s]) for s in acks if s in firsts]
    closed = [_minutes(firsts[s], closes[s]) for s in closes if s in firsts]
    return {
        # The dataset the series and SLO rows are read from: the newest open incident's.
        "focus_dataset": newest_open or newest,
        "open_incidents": open_count,
        "by_severity": by_severity,
        "needs_human": groups["human"],
        "escalated": escalated,
        "resolved": resolved,
        "mtta_min": round(sum(acked) / len(acked), 1) if acked else None,
        "mttr_min": round(sum(closed) / len(closed), 1) if closed else None,
        "mtta_n": len(acked),
        "mttr_n": len(closed),
        "agent_steps": steps,
        "agent_rejected": rejected,
        "agent_tokens": tokens,
        "kill_switch": automation.snapshot()["active"],
        "lifecycle": [{"key": key, "label": label, "count": groups[key]} for key, label, _ in LIFECYCLE_GROUPS],
        "causes": [{"key": key, "count": count} for key, count in causes.most_common()],
        "guards": [{"name": name, "count": count} for name, count in holds.most_common()],
        "queue": queue,
    }


def scopes(services=None):
    rows = HandoffIncident.objects.all()
    if services is not None:
        rows = rows.filter(scope__in=services)
    return sorted(set(rows.values_list("scope", flat=True)))


def paged_incidents(limit=10):
    """Incidents whose evidence fired a page tier, newest first, with when each opened and closed.

    Over fixtures there is no live indicator to watch; the indicator crossing the page
    threshold is what opened these incidents, and the named closure is what cleared it.
    """
    out = []
    for row in HandoffIncident.objects.order_by("-created_at"):
        diagnosis = row.packet.get("diagnosis") if isinstance(row.packet, dict) else None
        alert = (diagnosis or {}).get("alert") or {}
        if alert.get("route") != "page":
            continue
        stream = str(row.pk)
        opened = EventRecord.objects.filter(stream_id=stream).order_by("version").values_list(
            "occurred_at", flat=True).first()
        closed = EventRecord.objects.filter(stream_id=stream, type="h3_closed").values_list(
            "occurred_at", flat=True).first()
        out.append({"id": stream, "dataset_id": row.dataset_id, "scope": row.scope, "text": alert.get("text", ""),
                    "firing": list(alert.get("page_tiers") or diagnosis.get("firing_tiers") or []),
                    "opened_at": opened, "closed_at": closed, "open": closed is None})
        if len(out) >= limit:
            break
    return out


def worker_state(stale_after_seconds, now=None):
    now = now or datetime.now(timezone.utc)
    beat = WorkerHeartbeat.objects.order_by("-last_seen").first()
    queued = ReasoningJob.objects.filter(status="queued").aggregate(count=Count("pk"), oldest=Min("queued_at"))
    jobs = dict(ReasoningJob.objects.values("status").annotate(n=Count("pk")).order_by().values_list("status", "n"))
    if beat is None:
        state = "absent"
    else:
        state = "running" if (now - beat.last_seen).total_seconds() <= stale_after_seconds else "stale"
    return {
        "state": state,
        "queue_age_s": round((now - queued["oldest"]).total_seconds()) if queued["oldest"] else None,
        "backlog": queued["count"],
        "last_heartbeat_at": beat.last_seen.isoformat() if beat else None,
        "worker_id": beat.worker_id if beat else None,
        "openai_configured": beat.openai_configured if beat else None,
        "oldest_queued_at": queued["oldest"],
        "last_seen": beat.last_seen if beat else None,
        "jobs": {"finished": jobs.get("finished", 0), "failed": jobs.get("failed", 0),
                 "queued": jobs.get("queued", 0), "running": jobs.get("running", 0)},
    }


def event_count():
    return EventRecord.objects.aggregate(last=Max("pk"), n=Count("pk"))

