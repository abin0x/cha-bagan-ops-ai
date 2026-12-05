"""The agent page: the configuration in force, the adapters, usage and the changes people made.

Every figure is read from the configuration files and the event store at the moment of
the request. Nothing here changes state.
"""
from collections import Counter
from datetime import timedelta

from django.utils import timezone

from adapters.persistence import automation
from adapters.persistence.models import EventRecord, HandoffIncident, WorkerHeartbeat
from config.container import container
from core.agent.policy import READ_TOOLS, TERMINAL_TOOLS
from core.lifecycle import phases
from core.safety.policy import LEVELS

HEARTBEAT_FRESH = timedelta(minutes=2)
EXECUTED = ("route_action_executed", "controlled_pr_requested")
PER_INCIDENT = 12

LEVEL_TEXT = {
    "L0": ("Observe", "Reads telemetry and explains. Proposes nothing and executes nothing. Every incident is at L0 "
                      "while the kill switch is on."),
    "L1": ("Suggest", "Proposes attributions and plans; a named human confirms each one. Every Git remediation "
                      "stays here: a person releases the pull request and approves the merge."),
    "L2": ("Act with approval", "Executes an action on the cluster after a named human approves that exact "
                                "action and its arguments."),
    "L3": ("Act within guardrails", "Executes idempotent, reversible, allowlisted actions (a circuit-break on one "
                                    "route) with no named approval, then reports. The safety chain still decides."),
}

GUARDRAILS = (
    ("input", "Input", "Logs, commit messages, PR text and span attributes are data. Instructions found in them are "
                       "flagged as evidence and never followed (scenario Q)."),
    ("tool", "Tool", "Only allowlisted tools, arguments checked against a JSON schema, no shell and no cluster write. "
                     "The one write, a simulated circuit-break, needs a dry run and an idempotency key."),
    ("output", "Output", "Model output must parse against the schema and cite evidence IDs that exist; an unknown ID "
                         "is rejected, and no invented probability is accepted."),
    ("policy", "Policy", "The safety chain decides whether an action may run. No model output can raise an autonomy "
                         "level: only a named SRE changes it."),
    ("budget", "Budget", "Per incident: steps, tool calls, tokens and wall-clock time; per hour: executed actions; a "
                         "repeated identical plan is a loop. A breach stops the agent and escalates with its trajectory."),
)


def _effective(row, policy, stopped):
    if stopped or row.automation_paused:
        return policy.kill_switch_level
    return row.autonomy_level if row.autonomy_level in LEVELS else policy.level


def _model_status():
    beat = WorkerHeartbeat.objects.order_by("-last_seen").first()
    if beat is None or timezone.now() - beat.last_seen > HEARTBEAT_FRESH:
        return "unreachable", "No worker has reported in the last two minutes."
    if beat.openai_configured:
        return "ready", "The worker holds a hosted model configuration; the key itself is never shown."
    return "standby", "The worker has no hosted model configured; incidents run on the rules adapter."


def _usage(rows, policy, stopped):
    ids = [str(row.pk) for row in rows]
    steps, tokens, rejected = Counter(), Counter(), Counter()
    for stream, payload in EventRecord.objects.filter(
            stream_id__in=[f"agent:{i}" for i in ids], type="agent_step").values_list("stream_id", "payload"):
        payload = payload if isinstance(payload, dict) else {}
        incident = stream.split(":", 1)[1]
        if payload.get("tool") is not None or payload.get("outcome") != "stopped":
            steps[incident] += 1
        used = payload.get("tokens")
        total = used.get("total") if isinstance(used, dict) else None
        tokens[incident] += total if type(total) is int and total > 0 else 0
        if any(isinstance(d, dict) and d.get("outcome") in ("reject", "stop") and d.get("code")
               for d in payload.get("guardrail_decisions") or []):
            rejected[incident] += 1
    for stream, payload in EventRecord.objects.filter(stream_id__in=ids, type="fault_output_checked").values_list(
            "stream_id", "payload"):
        if isinstance(payload, dict) and payload.get("decision") == "rejected":
            rejected[stream] += 1
    since = timezone.now() - timedelta(hours=1)
    executed = EventRecord.objects.filter(type__in=EXECUTED, occurred_at__gte=since).count()
    per_incident = []
    for row in rows:
        key = str(row.pk)
        usage = row.usage if isinstance(row.usage, dict) else {}
        own_steps = max(usage.get("steps", 0) if type(usage.get("steps")) is int else 0, steps[key])
        own_tokens = max(usage.get("tokens", 0) if type(usage.get("tokens")) is int else 0, tokens[key])
        if not (own_steps or own_tokens or rejected[key]):
            continue
        per_incident.append({
            "incident_id": key, "title": f"{row.dataset_id} · {row.scope}", "steps": own_steps,
            "rejected": rejected[key], "tokens": own_tokens, "autonomy": _effective(row, policy, stopped),
            "lifecycle": phases.snapshot(row.state)["status"],
        })
    per_incident.sort(key=lambda item: -item["steps"])
    return {
        "steps": sum(item["steps"] for item in per_incident),
        "rejected": sum(item["rejected"] for item in per_incident),
        "tokens": sum(item["tokens"] for item in per_incident),
        "max_steps_used": per_incident[0]["steps"] if per_incident else 0,
        "actions_last_hour": executed,
        "per_incident": per_incident[:PER_INCIDENT],
    }


def _actor(name, role):
    return {"id": name, "name": name, "role": role or "sre", "kind": "human"}


def _history(ids, policy):
    """Changes people made to what the agent may do: the kill switch and incident levels."""
    items = []
    rows = EventRecord.objects.filter(type="kill_switch_changed").order_by("-occurred_at")[:10]
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        state = "on: every incident at " + policy.kill_switch_level if payload.get("active") else "off"
        items.append((row.occurred_at, {"at": row.occurred_at.isoformat(), "actor": _actor(row.actor, payload.get("role")),
                                        "changes": [f"kill switch {state}"], "rationale": payload.get("rationale", "")}))
    rows = EventRecord.objects.filter(type="autonomy_level_changed", stream_id__in=ids).order_by("-occurred_at")[:10]
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        before = payload.get("from") or f"default {policy.level}"
        items.append((row.occurred_at, {
            "at": row.occurred_at.isoformat(), "actor": _actor(row.actor, payload.get("role")),
            "changes": [f"incident {row.stream_id[:8]} autonomy {before} → {payload.get('to')}"],
            "rationale": payload.get("rationale", ""),
        }))
    items.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in items[:10]]


def agent_view(*, services=None):
    box = container()
    agent = box.agent_policy()
    safety = box.safety_policy()
    stopped = automation.snapshot()["active"]
    rows = HandoffIncident.objects.all()
    if services is not None:
        rows = rows.filter(scope__in=services)
    rows = list(rows.order_by("-created_at"))
    status, detail = _model_status()
    allowed = set(agent.allowed_tools)
    return {
        "config": {
            "reasoning": {
                "adapter": "llm" if status == "ready" else "rules",
                "loop": getattr(box.ports, "reasoning_loop", "single_shot"),
                "llm": {"provider": "openai", "model": "configured in the worker environment",
                        "endpoint": "https://api.openai.com/v1/responses", "timeout_seconds": 30},
            },
            "autonomy": {
                "default": safety.level,
                "per_action": {name: rule.level for name, rule in safety.actions.items()},
                "kill_switch": stopped,
            },
            "tools": {
                "read": [name for name in READ_TOOLS if name in allowed],
                "propose": [name for name in TERMINAL_TOOLS if name in allowed],
                "write": [],
            },
            "budgets": {
                "max_agent_steps": agent.max_steps, "max_tool_calls": agent.max_tool_calls,
                "max_tokens": agent.max_tokens, "max_wall_clock_seconds": agent.max_seconds,
                "max_identical_plans": agent.max_identical_plans,
                "max_actions_per_hour": agent.max_executed_actions_per_hour,
            },
            "approvals": {"timeout_minutes": int(safety.approval_timeout.total_seconds() // 60),
                          "on_timeout": safety.on_approval_timeout},
        },
        "levels": [{"id": level, "label": LEVEL_TEXT[level][0], "detail": LEVEL_TEXT[level][1]} for level in LEVELS],
        "adapters": [
            {"id": "rules", "label": "Deterministic rules", "status": "ready",
             "detail": "Runs the same tools in a fixed order, so the workflow runs with no model and no key."},
            {"id": "llm", "label": "Hosted model (OpenAI Responses API)", "status": status, "detail": detail},
            {"id": "fault", "label": "Fault replay (scenario R)", "status": "ready",
             "detail": "Replays the recorded faulty model outputs through every guardrail layer."},
        ],
        "usage": _usage(rows, safety, stopped),
        "guardrail_layers": [{"id": key, "label": label, "detail": text} for key, label, text in GUARDRAILS],
        "history": _history([str(row.pk) for row in rows], safety),
        "can_edit": False,
        "edit_reason": "The agent's limits are read from config/agent.yaml and config/safety.yaml when used; change "
                       "the file. An incident's level is set on the incident by a named SRE; the kill switch is a "
                       "named SRE control.",
    }
