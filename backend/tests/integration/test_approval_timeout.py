"""An approval request older than the policy's limit escalates and never runs.

The worker's sweep escalates held route actions and plans waiting for their release; a
request answered after the limit escalates at that moment. Nothing is approved or
executed by waiting."""
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from adapters.persistence import handoff
from adapters.persistence.models import GuardedAction, HandoffIncident, SimulatedRoute
from tests.integration.test_guarded_actions import (
    ACTION, first_route, history, request, reviewed_incident, set_level,
)
from tests.integration.test_investigator_handoff import command, provider_wire, signed_in  # noqa: F401
from tests.integration.test_lifecycle_wiring import assert_stream_rebuilds_to_the_row

pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]


def test_a_held_action_older_than_the_limit_escalates_and_never_runs(provider_wire, monkeypatch):
    sre, platform, _, url, shown = reviewed_incident()
    option = first_route(shown)
    assert set_level(sre, url, "L2", 0).status_code == 200
    held = request(platform, url, "ask", option["target"], acknowledged_holds=option["clearable_holds"])
    entry, = held.json()["route_actions"]

    later = timezone.now() + timedelta(minutes=9)
    monkeypatch.setattr("django.utils.timezone.now", lambda: later)
    call_command("run_worker", once=True)
    assert GuardedAction.objects.get().status == "held", "younger than the limit"

    later = later + timedelta(minutes=2)
    call_command("run_worker", once=True)
    row = GuardedAction.objects.get()
    assert row.status == "escalated"
    timed_out, = history(platform, url, "approval_timed_out")
    assert timed_out["request"] == "route_action" and timed_out["approved"] is False
    assert (timed_out["effect_key"], timed_out["action"], timed_out["target"]) == (
        entry["effect_key"], ACTION, option["target"])
    assert timed_out["limit_minutes"] == 10 and timed_out["waited_minutes"] >= 10
    call_command("run_worker", once=True)
    assert len(history(platform, url, "approval_timed_out")) == 1, "escalated once"

    raised = set_level(sre, url, "L3", 1)
    assert raised.status_code == 200 and raised.json()["reevaluated"] == []
    again = request(platform, url, "again", option["target"], acknowledged_holds=option["clearable_holds"])
    assert again.status_code == 409 and again.json()["error"] == "approval-timed-out"
    approve = request(sre, url, "approve", option["target"], approve=True, plan_key=entry["plan_key"])
    assert approve.status_code == 409 and approve.json()["error"] == "approval-timed-out"
    assert GuardedAction.objects.get().status == "escalated"
    assert not SimulatedRoute.objects.exists()
    assert history(platform, url, "route_action_executed") == []


def test_a_request_answered_after_the_limit_escalates_even_before_the_sweep(provider_wire, monkeypatch):
    sre, platform, _, url, shown = reviewed_incident()
    option = first_route(shown)
    assert set_level(sre, url, "L2", 0).status_code == 200
    entry, = request(platform, url, "ask", option["target"],
                     acknowledged_holds=option["clearable_holds"]).json()["route_actions"]
    later = timezone.now() + timedelta(minutes=11)
    monkeypatch.setattr("django.utils.timezone.now", lambda: later)
    late = request(sre, url, "late-approval", option["target"], approve=True, plan_key=entry["plan_key"])
    assert late.status_code == 409 and late.json()["error"] == "approval-timed-out"
    assert GuardedAction.objects.get().status == "escalated"
    assert len(history(platform, url, "approval_timed_out")) == 1
    assert not SimulatedRoute.objects.exists()


def proposed(sre, key):
    started = command(sre, "/incidents", key, dataset_id=handoff.CONTROLLED_DATASET)
    assert started.status_code == 202, started.content
    url = "/incidents/" + started.json()["id"]
    call_command("run_worker", once=True)
    reviewed = sre.get(url).json()
    assert reviewed["state"] == "AWAITING_REVIEW", reviewed["jobs"]
    assert command(sre, url + "/attribution", key + "-h1", decision="confirm",
                   finding_revision=reviewed["finding_revision"],
                   evidence_digest=reviewed["evidence_digest"]).status_code == 202
    call_command("run_worker", once=True)
    shown = sre.get(url).json()
    assert shown["state"] == "PROPOSED", shown["jobs"]
    return started.json()["id"], url, shown


def test_a_plan_waiting_for_its_release_longer_than_the_limit_escalates(provider_wire, monkeypatch):
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    base = timezone.now()
    older_id, older_url, older = proposed(sre, "older")

    clock = {"now": base + timedelta(minutes=6)}
    monkeypatch.setattr("django.utils.timezone.now", lambda: clock["now"])
    younger_id, younger_url, _ = proposed(sre, "younger")

    clock["now"] = base + timedelta(minutes=12)
    call_command("run_worker", once=True)
    late = sre.get(older_url).json()
    assert (late["status"], late["phase"]) == ("ESCALATED", "APPROVAL_TIMED_OUT")
    timed_out, = history(sre, older_url, "approval_timed_out")
    assert timed_out["request"] == "plan_release" and timed_out["approved"] is False
    assert timed_out["limit_minutes"] == 10 and timed_out["waited_minutes"] >= 10
    move, = [entry for entry in late["history"] if entry["type"] == "approval_timed_out"]
    steps = move["payload"]["lifecycle"]["moves"][0]["steps"]
    assert steps == [{"trigger": "approval_timed_out", "from_status": "AWAITING_APPROVAL", "to_status": "ESCALATED"}]
    incident, _ = assert_stream_rebuilds_to_the_row(older_id)
    assert incident.status.value == "ESCALATED"

    release = command(platform, older_url + "/actions", "release", plan_revision=older["finding_revision"],
                      plan_digest=older["proposal_digest"])
    assert release.status_code == 409 and release.json()["error"] == "invalid-transition"

    young = sre.get(younger_url).json()
    assert (young["status"], young["phase"]) == ("AWAITING_APPROVAL", "PROPOSED")
    assert history(sre, younger_url, "approval_timed_out") == []
    call_command("run_worker", once=True)
    assert len(history(sre, older_url, "approval_timed_out")) == 1
    assert HandoffIncident.objects.get(pk=younger_id).state == "PROPOSED"
