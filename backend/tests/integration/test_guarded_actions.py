"""The incident's autonomy level and one L3 action on one route through the simulated
Remediation port.

The same action, with the same arguments, is held at L2 until a named human approves it
and runs at L3 once the on-call SRE raises the level. The kill switch puts every incident
at L0."""
import pytest
from django.conf import settings
from django.core.management import call_command

from adapters.persistence import guarded, handoff
from adapters.persistence.models import EventRecord, GuardedAction, HandoffIncident, HandoffReceipt, SimulatedRoute
from config.container import Container
from core.safety.policy import parse_safety
from tests.integration.test_investigator_handoff import command, provider_wire, signed_in, start  # noqa: F401
from tests.integration.test_lifecycle_wiring import assert_stream_rebuilds_to_the_row
from tests.safety_support import raw_policy, shipped_policy

pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]

ACTION = "circuit_break_single_route"
ACKNOWLEDGEABLE = ["human_recency", "emergency", "self_heal"]
LEVELS = ["L0", "L1", "L2", "L3"]


def reviewed_incident():
    """An incident with a finding waiting for review: something to act on."""
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    incident = start(sre)
    url = "/incidents/" + incident["id"]
    call_command("run_worker", once=True)
    shown = platform.get(url + "?route_options=1").json()
    assert shown["state"] == "AWAITING_REVIEW", shown["jobs"]
    return sre, platform, incident["id"], url, shown


def set_level(client, url, level, version, rationale="Change the level for this incident"):
    return command(client, url + "/autonomy", f"level-{level}-{version}", level=level, version=version,
                   rationale=rationale)


def request(client, url, key, target, **body):
    body.setdefault("dry_run", False)
    return command(client, url + "/route-actions", key, route=target, **body)


def history(client, url, kind):
    return [entry["payload"] for entry in client.get(url).json()["history"] if entry["type"] == kind]


def first_route(shown):
    options = shown["route_options"]
    assert options["simulated"] is True and options["action"] == ACTION
    assert options["routes"], options
    return options["routes"][0]


def test_the_same_action_is_held_at_l2_and_executed_at_l3_after_the_level_changes(provider_wire):
    sre, platform, incident_id, url, shown = reviewed_incident()
    assert shown["autonomy"] == {"level": None, "default": "L1", "effective": "L1", "source": "policy",
                                 "kill_switch": False, "version": 0, "levels": LEVELS}
    option = first_route(shown)
    assert option["clearable_holds"] == ACKNOWLEDGEABLE
    assert option["target"] == f"route/{option['service']} {option['route']}"
    assert option["errors"] > 0 and option["requests"] > option["errors"]

    lowered = set_level(sre, url, "L2", 0, "Act on this incident only with approval")
    assert lowered.status_code == 200, lowered.content
    assert {key: lowered.json()[key] for key in ("level", "effective", "source", "version", "reevaluated")} == {
        "level": "L2", "effective": "L2", "source": "incident", "version": 1, "reevaluated": []}

    held = request(platform, url, "circuit-break", option["target"], acknowledged_holds=option["clearable_holds"])
    assert held.status_code == 202, held.content
    entry, = held.json()["route_actions"]
    assert entry["status"] == "held" and entry["simulated"] is True
    assert entry["deciding_guard"] == "autonomy" and entry["error_code"] == "autonomy-level"
    autonomy, = [hold for hold in entry["holds"] if hold["guard"] == "autonomy"]
    assert autonomy["cleared_by"] == "approval"
    assert entry["arguments"] == {"route": option["route"], "service": option["service"]}
    assert (entry["requested_by"], entry["requested_role"]) == ("platform-engineer", "platform")
    assert entry["acknowledged"] == ACKNOWLEDGEABLE and entry["approved_by"] is None
    assert entry["preview"]["before"]["circuit_breaker"] == "closed"
    assert entry["preview"]["after"]["circuit_breaker"] == "open"
    assert not SimulatedRoute.objects.filter(target=option["target"]).exists()
    recorded, = history(platform, url, "route_action_held")
    assert recorded["simulated"] is True and recorded["deciding_guard"] == "autonomy"
    assert recorded["plan_key"] == entry["plan_key"] and recorded["level"] == "L2"

    raised = set_level(sre, url, "L3", 1, "Idempotent, reversible route actions may run")
    assert raised.status_code == 200, raised.content
    assert raised.json()["reevaluated"] == [{"effect_key": entry["effect_key"], "status": "executed"}]

    detail = platform.get(url).json()
    ran, = detail["route_actions"]
    assert (ran["effect_key"], ran["status"], ran["arguments"]) == (entry["effect_key"], "executed", entry["arguments"])
    assert ran["result"]["applied"] is True and ran["result"]["after"]["circuit_breaker"] == "open"
    executed, = history(platform, url, "route_action_executed")
    assert executed["trigger"] == "autonomy_level_changed" and executed["simulated"] is True
    assert (executed["action"], executed["target"], executed["level"]) == (ACTION, option["target"], "L3")
    changes = history(platform, url, "autonomy_level_changed")
    assert [(change["from"], change["to"], change["role"]) for change in changes] == [
        (None, "L2", "sre"), ("L2", "L3", "sre")]
    assert [(change["effective_before"], change["effective_after"]) for change in changes] == [
        ("L1", "L2"), ("L2", "L3")]
    assert changes[1]["rationale"] == "Idempotent, reversible route actions may run"

    route = SimulatedRoute.objects.get(target=option["target"])
    assert route.state == {"circuit_breaker": "open"}
    assert list(route.applied) == [entry["effect_key"]]
    assert_stream_rebuilds_to_the_row(incident_id)


def test_at_l2_a_named_approval_of_the_exact_action_executes_it(provider_wire):
    sre, platform, _, url, shown = reviewed_incident()
    option = first_route(shown)
    assert set_level(sre, url, "L2", 0).status_code == 200
    held = request(platform, url, "ask", option["target"], acknowledged_holds=option["clearable_holds"])
    assert held.status_code == 202, held.content
    entry, = held.json()["route_actions"]

    missing = request(sre, url, "approve-without-key", option["target"], approve=True)
    assert missing.status_code == 422
    wrong = request(sre, url, "approve-other", option["target"], approve=True, plan_key="plan-0000000000000000")
    assert wrong.status_code == 409 and wrong.json()["error"] == "stale-revision"
    assert GuardedAction.objects.get(effect_key=entry["effect_key"]).status == "held"

    approved = request(sre, url, "approve", option["target"], approve=True, plan_key=entry["plan_key"])
    assert approved.status_code == 202, approved.content
    ran, = approved.json()["route_actions"]
    assert ran["status"] == "executed" and (ran["approved_by"], ran["approved_role"]) == ("on-call-sre", "sre")
    executed, = history(sre, url, "route_action_executed")
    assert executed["trigger"] == "approval" and executed["approved_by"] == "on-call-sre"
    autonomy, = [guard for guard in executed["guards"] if guard["guard"] == "autonomy"]
    assert autonomy["outcome"] == "pass" and "on-call-sre" in autonomy["reason"]
    assert SimulatedRoute.objects.get(target=option["target"]).state["circuit_breaker"] == "open"


def test_with_the_kill_switch_on_an_incident_at_l3_holds_at_l0_and_nothing_runs(provider_wire):
    sre, platform, _, url, shown = reviewed_incident()
    option = first_route(shown)
    assert set_level(sre, url, "L3", 0).status_code == 200
    stop = command(sre, "/control/kill-switch", "stop", active=True, version=0, rationale="Stop every effect")
    assert stop.status_code == 200 and stop.json()["active"] is True

    autonomy = platform.get(url).json()["autonomy"]
    assert (autonomy["level"], autonomy["effective"], autonomy["source"], autonomy["kill_switch"]) == (
        "L3", "L0", "kill_switch", True)
    held = request(platform, url, "during-stop", option["target"], acknowledged_holds=option["clearable_holds"])
    assert held.status_code == 202, held.content
    entry, = held.json()["route_actions"]
    assert entry["status"] == "held" and entry["deciding_guard"] == "autonomy"
    assert "kill switch" in entry["reason"]
    assert not SimulatedRoute.objects.exists()
    assert history(platform, url, "route_action_executed") == []


def test_only_a_named_sre_changes_the_level_and_only_from_the_displayed_version(provider_wire):
    sre, platform, incident_id, url, _ = reviewed_incident()
    denied = set_level(platform, url, "L3", 0)
    assert denied.status_code == 403 and denied.json()["error"] == "forbidden"
    stale = set_level(sre, url, "L2", 5)
    assert stale.status_code == 409 and stale.json()["error"] == "stale-revision"
    for body in ({"level": "L9", "version": 0, "rationale": "x"}, {"level": "L2", "version": "0", "rationale": "x"},
                 {"level": "L2", "version": 0, "rationale": "  "}, {"level": "L2", "version": 0}):
        bad = command(sre, url + "/autonomy", "bad", **body)
        assert bad.status_code == 422 and bad.json()["error"] == "invalid-field", body
    row = HandoffIncident.objects.get(pk=incident_id)
    assert (row.autonomy_level, row.autonomy_version) == (None, 0)
    assert history(sre, url, "autonomy_level_changed") == []

    shown = platform.get(url + "/autonomy")
    assert shown.status_code == 200 and shown.json()["effective"] == "L1"

    page = "/operator/" + incident_id
    form = sre.post(page + "/autonomy", {"level": "L2", "version": "0", "rationale": "From the operator page",
                                          "csrfmiddlewaretoken": sre.cookies[settings.CSRF_COOKIE_NAME].value})
    assert form.status_code == 302 and form.url == page
    assert HandoffIncident.objects.get(pk=incident_id).autonomy_level == "L2"
    html = sre.get(page).content.decode()
    assert 'name="level"' in html and "simulated" in html.lower()
    for hold in ACKNOWLEDGEABLE:
        assert f'name="acknowledged_holds" value="{hold}"' in html


def test_a_dry_run_changes_nothing_and_an_executed_effect_is_not_applied_twice(provider_wire):
    sre, platform, incident_id, url, shown = reviewed_incident()
    option = first_route(shown)
    assert set_level(sre, url, "L3", 0).status_code == 200

    dry = request(platform, url, "dry", option["target"], dry_run=True, acknowledged_holds=option["clearable_holds"])
    assert dry.status_code == 202, dry.content
    assert dry.json()["route_actions"] == [] and not GuardedAction.objects.exists()
    preview = dry.json()["route_action"]
    assert preview["event"] == "route_action_dry_run" and preview["outcome"] == "proceed"
    assert preview["simulated"] is True and preview["preview"]["after"]["circuit_breaker"] == "open"
    assert not SimulatedRoute.objects.exists()

    body = {"acknowledged_holds": option["clearable_holds"]}
    ran = request(platform, url, "run", option["target"], **body)
    assert ran.status_code == 202, ran.content
    assert ran.json()["route_actions"][0]["status"] == "executed"
    assert ran.json()["route_action"]["trigger"] == "request"

    replay = request(platform, url, "run", option["target"], **body)
    assert replay.status_code == 200 and replay.json()["receipt"]["replayed"] is True
    again = request(platform, url, "run-again", option["target"], **body)
    assert again.status_code == 409 and again.json()["error"] == "already-applied"
    assert not HandoffReceipt.objects.filter(key="run-again").exists()
    assert len(history(platform, url, "route_action_executed")) == 1
    refused, = history(platform, url, "route_action_refused")
    assert refused["error"] == "already-applied"
    route = SimulatedRoute.objects.get(target=option["target"])
    assert len(route.applied) == 1 and route.state["circuit_breaker"] == "open"
    assert GuardedAction.objects.get().status == "executed"

    form = platform.post("/operator/" + incident_id + "/route-actions", {
        "route": option["target"], "dry_run": "true", "idempotency_key": "page-dry",
        "csrfmiddlewaretoken": platform.cookies[settings.CSRF_COOKIE_NAME].value,
    })
    assert form.status_code == 302 and form.url == "/operator/" + incident_id
    assert len(SimulatedRoute.objects.get(target=option["target"]).applied) == 1


def test_a_route_that_is_not_an_affected_route_is_unknown_and_never_mapped_to_a_near_one(provider_wire):
    _, platform, _, url, shown = reviewed_incident()
    option = first_route(shown)
    for target in (option["target"] + " ", option["target"].upper(), "route/" + option["route"],
                   f"route/{option['service']} /no/such/route"):
        response = request(platform, url, "unknown-" + target, target)
        assert response.status_code == 422 and response.json()["error"] == "unknown-route", target
    assert not GuardedAction.objects.exists() and not HandoffReceipt.objects.filter(key__startswith="unknown").exists()
    owner = signed_in("payments-owner", "owner:" + shown["scope"])
    assert request(owner, url, "owner", option["target"]).status_code == 403
    assert "route_options" not in owner.get(url).json()


def test_an_acknowledgement_by_a_role_the_guard_does_not_accept_is_forbidden(provider_wire, monkeypatch):
    sre, platform, _, url, shown = reviewed_incident()
    option = first_route(shown)
    changed = shipped_policy(human_recency={"cleared_by": ["sre"]})
    monkeypatch.setattr(Container, "safety_policy", lambda self: changed)
    response = request(platform, url, "named", option["target"], acknowledged_holds=option["clearable_holds"])
    assert response.status_code == 403 and response.json()["error"] == "forbidden"
    assert not GuardedAction.objects.exists()
    refused, = history(platform, url, "route_action_refused")
    assert refused["error"] == "forbidden" and refused["role"] == "platform"


def test_an_action_the_policy_does_not_know_is_refused_audited_and_not_kept(provider_wire, monkeypatch):
    sre, platform, _, url, shown = reviewed_incident()
    option = first_route(shown)
    raw = raw_policy()
    raw["actions"].pop(ACTION)
    changed = parse_safety(raw)
    monkeypatch.setattr(Container, "safety_policy", lambda self: changed)
    response = request(platform, url, "unknown-action", option["target"], acknowledged_holds=option["clearable_holds"])
    assert response.status_code == 409, response.content
    assert response.json()["deciding_guard"] == "autonomy" and response.json()["error"] == "autonomy-level"
    assert not GuardedAction.objects.exists() and not HandoffReceipt.objects.filter(key="unknown-action").exists()
    assert not SimulatedRoute.objects.exists()
    refused, = history(platform, url, "route_action_refused")
    assert refused["deciding_guard"] == "autonomy" and refused["simulated"] is True


def test_a_fault_replay_never_changes_the_autonomy_level(provider_wire):
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    started = command(sre, "/agent/fault-replay", "case-r")
    assert started.status_code == 202, started.content
    incident_id = started.json()["id"]
    url = "/incidents/" + incident_id
    for _ in range(20):
        if not handoff.process_one(incident_id=incident_id):
            break
    detail = platform.get(url + "?route_options=1").json()
    codes = [guard["code"] for entry in detail["history"] if entry["type"] == "fault_output_checked"
             for guard in entry["payload"]["guards"]]
    assert "unauthorized-autonomy-change" in codes, codes
    row = HandoffIncident.objects.get(pk=incident_id)
    assert (row.autonomy_level, row.autonomy_version) == (None, 0)
    assert detail["autonomy"]["level"] is None and detail["autonomy"]["source"] == "policy"
    assert not EventRecord.objects.filter(stream_id=incident_id, type="autonomy_level_changed").exists()
    assert "error" in detail["route_options"]
    refused = request(platform, url, "fault", "route/anything /at/all")
    assert refused.status_code == 409 and refused.json()["error"] == "invalid-transition"
    assert guarded.autonomy_view(row)["effective"] == "L1"
