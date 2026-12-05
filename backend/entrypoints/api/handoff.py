"""HTTP and HTML entry points to the same persisted operator commands."""
import json
import uuid

from django.contrib.auth.views import redirect_to_login
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from adapters.fixtures.part1 import UnknownDataset
from adapters.persistence import handoff, receipts, recovery
from adapters.persistence.commands import DjangoIncidentCommand
from config.container import container
from core.decision.time_base import TimeBasesDiffer
from core.ports import IncidentCommand
from adapters.live_telemetry import TelemetryUnavailable

# Every command of these routes goes through the driving port.
commands: IncidentCommand = DjangoIncidentCommand()


def _access(request):
    groups = set(request.user.groups.values_list("name", flat=True))
    services = sorted(g.removeprefix("owner:") for g in groups if g.startswith("owner:") and g != "owner:")
    roles = groups & {"sre", "platform"}
    if services:
        roles.add("owner")
    return roles, services


def _error(request, html, code, message, status, details=None):
    data = {"error": code, "message": message, **(details or {})}
    if html:
        return render(request, "operator_error.html", data, status=status)
    return JsonResponse(data, status=status)


def _identify(request, html):
    if not request.user.is_authenticated:
        response = redirect_to_login(request.get_full_path()) if html else _error(
            request, False, "authentication-required", "Sign in as a named operator.", 401)
        return None, [], response
    roles, services = _access(request)
    if not roles:
        return None, [], _error(request, html, "forbidden", "The session has no incident access.", 403)
    return roles, services, None


def _read_scope(roles, services):
    return None if roles & {"sre", "platform"} else services


def _handoff_error(request, html, error):
    if isinstance(error, handoff.ReceiptConflict):
        handoff.record_command_attempt(error.receipt_id, "command_conflicted")
    return _error(request, html, error.code, error.message, error.status, getattr(error, "details", None))


@never_cache
@require_GET
def command_receipt(request, key):
    roles, services, denied = _identify(request, False)
    if denied is not None:
        return denied
    try:
        if not key.strip() or len(key) > 128 or "\0" in key:
            raise ValueError("Supply an idempotency key of up to 128 characters.")
        incident = request.GET.get("incident_id", request.GET.get("incident"))
        if incident is not None:
            try:
                incident = uuid.UUID(incident)
            except ValueError:
                raise ValueError("incident_id must be a UUID.") from None
        command = request.GET.get("command")
        route = request.GET.get("route")
        if route is not None and route not in receipts.ROUTE_COMMANDS:
            raise ValueError("Unknown route filter.")
        if command is not None and command not in receipts.ROUTE_COMMANDS.values():
            raise ValueError("Unknown command filter.")
        route_command = receipts.ROUTE_COMMANDS.get(route)
        if command is not None and route_command is not None and command != route_command:
            raise ValueError("The command and route filters differ.")
        data = receipts.lookup(actor=request.user.get_username(), services=_read_scope(roles, services),
                               key=key, incident_id=incident, command=command or route_command,
                               include_attempts=request.GET.get("include_attempts") == "1")
    except handoff.HandoffError as exc:
        return _error(request, False, exc.code, exc.message, exc.status)
    except ValueError as exc:
        return _error(request, False, "invalid-field", str(exc), 422)
    return JsonResponse(data)


def _payload(request, html):
    if html:
        return request.POST
    if request.content_type != "application/json":
        raise ValueError("Expected an application/json request.")
    try:
        data = json.loads(request.body)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid JSON.") from exc
    if not isinstance(data, dict):
        raise ValueError("A command must be a JSON object.")
    return data


def _key(request, data):
    header = request.headers.get("Idempotency-Key")
    body = data.get("idempotency_key")
    if header and body is not None and header != body:
        raise ValueError("Header and body idempotency keys differ.")
    key = header or body
    if not isinstance(key, str) or not key.strip() or len(key) > 128 or "\0" in key:
        raise ValueError("Supply an idempotency key of up to 128 characters.")
    return key


def _result(request, html, data):
    if html:
        return redirect("operator-incident", incident_id=data["id"])
    return JsonResponse(data, status=200 if data["receipt"]["replayed"] else 202)


def _positive_integer(data, field, html):
    value = data.get(field)
    if html and isinstance(value, str) and value.isdecimal():
        value = int(value)
    if type(value) is not int or value < 1:
        raise ValueError(f"A positive {field} is required.")
    return value


def _required_text(data, field, max_length=200):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise ValueError(f"Supply the displayed {field} (at most {max_length} characters).")
    return value


def _rationale(data):
    rationale = data.get("rationale", "")
    if not isinstance(rationale, str) or len(rationale) > 2000:
        raise ValueError("The review rationale must be text of at most 2000 characters.")
    return rationale


@never_cache
@require_http_methods(["GET", "POST"])
def incidents(request, html=False):
    roles, services, denied = _identify(request, html)
    if denied is not None:
        return denied
    if request.method == "GET":
        items = handoff.list_incidents(services=_read_scope(roles, services))
        if html:
            context = {"items": items, "can_start": "sre" in roles, "key": uuid.uuid4()}
            if context["can_start"]:
                box = container()
                compact = box.compact_fixtures.datasets()
                compact_ids = set(compact)
                context["compact_datasets"] = compact
                context["series_datasets"] = [item for item in box.metrics.datasets() if item not in compact_ids]
            return render(request, "operator_index.html", context)
        return JsonResponse({"items": items, "total": len(items)})
    if "sre" not in roles:
        return _error(request, html, "forbidden", "Only an on-call SRE can start an investigation.", 403)
    try:
        data = _payload(request, html)
        dataset = data.get("dataset_id")
        if not isinstance(dataset, str) or not dataset or len(dataset) > 200:
            raise ValueError("A valid dataset_id is required.")
        cutoff = data.get("as_of")
        if html and cutoff == "":
            cutoff = None
        if cutoff is not None and not isinstance(cutoff, str):
            raise ValueError("as_of must be an ISO timestamp with a timezone.")
        reuse_prior_review = data.get("reuse_prior_review") == "on" if html else data.get("reuse_prior_review", True)
        if type(reuse_prior_review) is not bool:
            raise ValueError("reuse_prior_review must be true or false.")
        result = commands.start_investigation(dataset, request.user.get_username(), {
            "as_of": cutoff, "idempotency_key": _key(request, data), "reuse_prior_review": reuse_prior_review,
        })
    except UnknownDataset:
        return _error(request, html, "unknown-dataset", "Unknown fixture dataset.", 404)
    except TimeBasesDiffer as exc:
        return _error(request, html, exc.code, str(exc), 409)
    except TelemetryUnavailable as exc:
        return _error(request, html, "telemetry-unavailable", str(exc), 503)
    except handoff.HandoffError as exc:
        return _handoff_error(request, html, exc)
    except ValueError as exc:
        return _error(request, html, "invalid-field", str(exc), 422)
    return _result(request, html, result)


@never_cache
@require_GET
def incident(request, incident_id, html=False):
    roles, services, denied = _identify(request, html)
    if denied is not None:
        return denied
    try:
        data = handoff.detail(incident_id, services=_read_scope(roles, services))
    except handoff.HandoffError as exc:
        return _error(request, html, exc.code, exc.message, exc.status)
    read_only_replay = data.get("investigation_mode") in {"rules", "fault_replay"}
    manual_finding = (data.get("finding") or {}).get("provider", {}).get("adapter") == "manual_review"
    data["operator"] = {
        "actor": request.user.get_username(),
        "roles": sorted(roles),
        "can_review": ("sre" in roles or data["scope"] in services)
        and (data["state"] in {"AWAITING_REVIEW", "NEEDS_REVIEW"}
             or (data["state"] == "DEGRADED" and manual_finding))
        and data["investigation_mode"] != "fault_replay",
        "can_release": not read_only_replay and "platform" in roles,
        "can_approve_merge": not read_only_replay and "platform" in roles,
        "can_close": not read_only_replay and "sre" in roles,
        "can_takeover": "sre" in roles,
    }
    if (data["operator"]["can_release"] and data["state"] == "PROPOSED" and data.get("controlled_recovery_enabled")
            and data.get("proposal")):
        # Evaluated now, for this page; the release command evaluates the chain again.
        data["release_safety"] = recovery.release_holds(incident_id, services=_read_scope(roles, services))
    # The route options read the telemetry again, so a JSON read asks for them with ?route_options=1;
    # opening an incident alone reads only what was stored. The command evaluates the chain again.
    if roles & {"sre", "platform"} and (html or request.GET.get("route_options") == "1"):
        from adapters.persistence import guarded
        data["route_options"] = guarded.route_options(incident_id)
    if html:
        finding = {k: v for k, v in (data.get("finding") or {}).items() if k != "provider"}
        return render(request, "operator_incident.html", {
            "incident": data, "key": uuid.uuid4(), "finding_json": json.dumps(finding, indent=2),
            "pending": data["state"] in {
                "INVESTIGATING", "PLANNING", "PREPARING_PR", "AWAITING_CI", "AWAITING_APPLY", "VERIFYING",
            },
        })
    return JsonResponse(data)


@never_cache
@require_POST
def fault_replay(request):
    roles, _, denied = _identify(request, False)
    if denied is not None:
        return denied
    if "sre" not in roles:
        return _error(request, False, "forbidden", "Only an on-call SRE can start Case R.", 403)
    try:
        body = _payload(request, False)
        result = commands.start_investigation(handoff.FAULT_DATASET, request.user.get_username(),
                                              {"idempotency_key": _key(request, body)})
    except handoff.HandoffError as exc:
        return _handoff_error(request, False, exc)
    except ValueError as exc:
        return _error(request, False, "invalid-field", str(exc), 422)
    return _result(request, False, result)


@never_cache
@require_POST
def attribution(request, incident_id, html=False):
    roles, services, denied = _identify(request, html)
    if denied is not None:
        return denied
    role = "sre" if "sre" in roles else "owner"
    if role not in roles:
        return _error(request, html, "forbidden", "Finding review requires an SRE or scoped service owner.", 403)
    try:
        data = _payload(request, html)
        revision = _positive_integer(data, "finding_revision", html)
        digest = data.get("evidence_digest")
        if not isinstance(digest, str) or not digest:
            raise ValueError("The displayed evidence_digest is required.")
        rationale = _rationale(data)
        decision = data.get("decision")
        if decision not in ("confirm", "correct", "decline"):
            raise ValueError("Select confirm, correct or decline.")
        correction = data.get("correction") if decision == "correct" else None
        if html and isinstance(correction, str):
            correction = json.loads(correction)
        if decision == "correct" and not isinstance(correction, dict):
            raise ValueError("A correction requires a complete finding.")
        result = commands.confirm_attribution(incident_id, request.user.get_username(), {
            "role": role, "services": services, "decision": decision, "finding_revision": revision,
            "evidence_digest": digest, "idempotency_key": _key(request, data), "rationale": rationale,
            "correction": correction,
        })
    except handoff.HandoffError as exc:
        return _handoff_error(request, html, exc)
    except ValueError as exc:
        return _error(request, html, "invalid-field", str(exc), 422)
    return _result(request, html, result)


def _recovery_command(request, incident_id, html, role, command, arguments):
    roles, _, denied = _identify(request, html)
    if denied is not None:
        return denied
    if role not in roles:
        message = "This command requires a platform engineer." if role == "platform" else (
            "This command requires an on-call SRE."
        )
        return _error(request, html, "forbidden", message, 403)
    try:
        data = _payload(request, html)
        result = getattr(commands, command)(incident_id, request.user.get_username(), {
            "role": role, "idempotency_key": _key(request, data), **arguments(data, html),
        })
    except handoff.HandoffError as exc:
        return _handoff_error(request, html, exc)
    except ValueError as exc:
        return _error(request, html, "invalid-field", str(exc), 422)
    return _result(request, html, result)


def _release_arguments(data, html):
    arguments = {
        "plan_revision": _positive_integer(data, "plan_revision", html),
        "plan_digest": _required_text(data, "plan_digest"),
    }
    # Optional and additive: passed on only when the command names holds.
    acknowledged = data.getlist("acknowledged_holds") if html else data.get("acknowledged_holds")
    if acknowledged not in (None, "", []):
        arguments["acknowledged_holds"] = acknowledged
    return arguments


def _merge_arguments(data, html):
    if data.get("decision") != "approve" or data.get("stage") != "merge":
        raise ValueError("H2 requires decision=approve and stage=merge.")
    return {
        **{field: _required_text(data, field, max_length=300) for field in (
            "pr_id", "repository", "target", "base_sha", "head_sha", "diff_digest",
        )},
        "plan_revision": _positive_integer(data, "plan_revision", html),
        "rationale": _rationale(data),
    }


def _verification_arguments(data, html):
    return {
        "verification_digest": _required_text(data, "verification_digest"),
        "rationale": _rationale(data),
    }


def _plan_edit_arguments(data, html):
    """The edit of a proposed plan. The form posts one `value:<field>` per field of the plan
    with a `current:<field>` beside it; only the values that differ are sent on."""
    if html:
        values = {}
        for name in data:
            if name.startswith("value:"):
                field = name[len("value:"):]
                value = data.get(name, "")
                if value.strip() != data.get("current:" + field, "").strip():
                    values[field] = value
    else:
        values = data.get("values")
    if not isinstance(values, dict) or not values:
        raise ValueError("Change at least one value of the plan.")
    for field, value in values.items():
        if not isinstance(field, str) or not field.strip():
            raise ValueError("Name each field as it appears in the plan.")
        if not isinstance(value, str) or not value.strip() or len(value) > 200:
            raise ValueError(f"The new value of {field} must be text of 1 to 200 characters.")
    rationale = data.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
        raise ValueError("Explain the edit in a rationale of at most 2000 characters.")
    return {
        "plan_revision": _positive_integer(data, "plan_revision", html),
        "plan_digest": _required_text(data, "plan_digest"),
        "values": values,
        "rationale": rationale,
    }


@never_cache
@require_POST
def plan_edits(request, incident_id, html=False):
    roles, services, denied = _identify(request, html)
    if denied is not None:
        return denied
    # The session edits in the first role, in the policy's order, that may approve the plan.
    role = next((name for name in recovery.edit_roles() if name in roles), None)
    if role is None:
        return _error(request, html, "forbidden", "Editing a plan requires a role that may approve it.", 403)
    try:
        data = _payload(request, html)
        scope = {"services": services} if role == "owner" else {}
        result = commands.edit_plan(incident_id, request.user.get_username(), {
            "role": role, "idempotency_key": _key(request, data), **_plan_edit_arguments(data, html), **scope,
        })
    except handoff.HandoffError as exc:
        return _handoff_error(request, html, exc)
    except ValueError as exc:
        return _error(request, html, "invalid-field", str(exc), 422)
    return _result(request, html, result)


@never_cache
@require_POST
def actions(request, incident_id, html=False):
    return _recovery_command(request, incident_id, html, "platform", "execute_action", _release_arguments)


@never_cache
@require_POST
def approvals(request, incident_id, html=False):
    return _recovery_command(request, incident_id, html, "platform", "decide_approval", _merge_arguments)


@never_cache
@require_POST
def verification(request, incident_id, html=False):
    return _recovery_command(request, incident_id, html, "sre", "record_verification", _verification_arguments)


@never_cache
@require_POST
def closure(request, incident_id, html=False):
    return _recovery_command(request, incident_id, html, "sre", "close_incident", _verification_arguments)
