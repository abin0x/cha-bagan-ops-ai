"""The running flow asks the lifecycle table for every move, and its stored events
rebuild to the status the row shows."""
from datetime import timedelta

import pytest
from django.core.management import call_command

from adapters.persistence.commands import DjangoIncidentCommand
from adapters.persistence.event_store import PostgresAuditStore
from adapters.persistence.models import EventRecord, HandoffIncident, HandoffReceipt
from adapters.persistence.recovery import POLL_INTERVAL
from adapters.remediation.local_git import LocalGitRecovery
from core.lifecycle import Status
from core.lifecycle.phases import replay, status_of
from core.ports.remediation import RecoveryTargetError
from tests.integration.test_controlled_recovery import (  # noqa: F401  (fixtures)
    advance_clock, exercise_controlled_recovery, h2_body, release_proposal, target,
)
from tests.integration.test_investigator_handoff import command, provider_wire, signed_in, start  # noqa: F401


pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]


def stream(incident_id):
    return PostgresAuditStore().load(str(incident_id))


def assert_stream_rebuilds_to_the_row(incident_id):
    """Fold the stored events through the lifecycle reducer: the result is the row's
    status now, and at every earlier event it is the status that event recorded."""
    row = HandoffIncident.objects.get(pk=incident_id)
    events = list(stream(incident_id))
    assert [event.version for event in events] == list(range(1, len(events) + 1))
    incident, phase = replay(str(incident_id), events)
    assert phase == row.state
    assert incident.status is status_of(row.state)
    for count in range(1, len(events) + 1):
        earlier, earlier_phase = replay(str(incident_id), events[:count])
        recorded = events[count - 1].payload["lifecycle"]
        assert (earlier.status.value, earlier_phase) == (recorded["status"], recorded["phase"]), count
    return incident, events


def moves(events):
    return [(move["from_phase"], move["to_phase"]) for event in events
            for move in event.payload["lifecycle"].get("moves", ())]


def test_a_full_case_a_run_rebuilds_from_its_events_to_the_status_of_the_row(target, advance_clock, provider_wire):
    closed = exercise_controlled_recovery(target, advance_clock)
    assert (closed["status"], closed["phase"], closed["state"]) == ("RESOLVED", "CLOSED", "CLOSED")

    incident, events = assert_stream_rebuilds_to_the_row(closed["id"])
    assert list(DjangoIncidentCommand().history(closed["id"])) == events, "the port reads the same stream"
    assert incident.status is Status.RESOLVED and incident.closure.trigger == "close"
    assert [event.trigger for event in incident.history[1:]] == [
        "start_attribution", "attribute_cause", "start_planning", "request_approval", "approve",
        "request_approval", "approve", "complete_execution", "record_recovery", "close",
    ]
    assert moves(events) == [
        (None, "INVESTIGATING"), ("INVESTIGATING", "AWAITING_REVIEW"), ("AWAITING_REVIEW", "PLANNING"),
        ("PLANNING", "PROPOSED"), ("PROPOSED", "PREPARING_PR"), ("PREPARING_PR", "AWAITING_H2"),
        ("AWAITING_H2", "AWAITING_CI"), ("AWAITING_CI", "AWAITING_APPLY"), ("AWAITING_APPLY", "VERIFYING"),
        ("VERIFYING", "AWAITING_H3"), ("AWAITING_H3", "CLOSED"),
    ]
    by_type = {event.type: event.payload["lifecycle"] for event in events}
    assert [(move["from_phase"], move["to_phase"]) for move in by_type["finding_admitted"]["moves"]] == [
        ("INVESTIGATING", "AWAITING_REVIEW"), ("AWAITING_REVIEW", "PLANNING"),
    ]
    assert by_type["finding_reviewed"] == {"status": "PLANNING", "phase": "PLANNING"}
    assert by_type["h2_merge_approved"]["status"] == "EXECUTING" and by_type["h2_merge_approved"]["phase"] == "AWAITING_CI"
    assert by_type["verification_acknowledged"] == {"status": "VERIFYING", "phase": "AWAITING_H3"}
    assert by_type["h3_closed"]["moves"][0]["steps"] == [
        {"trigger": "close", "from_status": "VERIFYING", "to_status": "RESOLVED"}]


def test_a_recovery_held_on_a_permanent_error_is_escalated_and_rebuilds_the_same(
        target, advance_clock, provider_wire, monkeypatch):
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    incident_id, url, pr = release_proposal(sre, platform)
    waiting = platform.get(url).json()
    assert (waiting["status"], waiting["phase"]) == ("AWAITING_APPROVAL", "AWAITING_H2")

    def unreadable(self, incident, pr_id):
        raise RecoveryTargetError("target-unreadable", "The controlled target cannot be read.")

    with monkeypatch.context() as patch:
        patch.setattr(LocalGitRecovery, "inspect_pull_request", unreadable)
        advance_clock(POLL_INTERVAL)
        call_command("run_worker", once=True)
    held = platform.get(url).json()
    assert (held["status"], held["phase"], held["state"]) == ("ESCALATED", "RECOVERY_HELD", "RECOVERY_HELD")
    assert held["recovery"]["hold_reason"] == "target-unreadable"

    incident, events = assert_stream_rebuilds_to_the_row(incident_id)
    assert incident.status is Status.ESCALATED
    last = incident.history[-1]
    assert (last.from_status, last.trigger, last.reason) == ("AWAITING_APPROVAL", "escalate", "target-unreadable")
    assert events[-1].type == "controlled_recovery_held"

    advance_clock(timedelta(minutes=5))
    call_command("run_worker", once=True)
    refused = command(platform, url + "/approvals", "too-late", **h2_body(pr))
    assert refused.status_code == 409 and refused.json()["error"] == "invalid-transition"
    assert len(stream(incident_id)) == len(events), "nothing moves a held recovery"


def test_an_applied_revision_that_changes_during_verification_holds_the_recovery(
        target, advance_clock, provider_wire, monkeypatch):
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    incident_id, url, pr = release_proposal(sre, platform)
    call_command("run_recovery_controller", once=True)
    advance_clock(timedelta(minutes=1))
    call_command("run_recovery_controller", once=True)
    assert command(platform, url + "/approvals", "h2", **h2_body(pr)).status_code == 202
    call_command("run_worker", once=True)
    call_command("run_recovery_controller", once=True)
    advance_clock(POLL_INTERVAL)
    call_command("run_worker", once=True)
    verifying = sre.get(url).json()
    assert (verifying["status"], verifying["phase"]) == ("VERIFYING", "VERIFYING")
    before = len(stream(incident_id))

    observe = LocalGitRecovery.observe_recovery

    def another_revision(self, incident):
        applied, samples = observe(self, incident)
        return {**applied, "revision": pr["base_sha"]}, samples

    monkeypatch.setattr(LocalGitRecovery, "observe_recovery", another_revision)
    advance_clock(POLL_INTERVAL)
    call_command("run_worker", once=True)          # no error: the move is one the table allows
    held = sre.get(url).json()
    assert (held["status"], held["phase"]) == ("ESCALATED", "RECOVERY_HELD")
    assert held["recovery"]["hold_reason"] == "applied-revision-changed"

    incident, events = assert_stream_rebuilds_to_the_row(incident_id)
    assert len(events) > before and events[-1].type == "controlled_recovery_held"
    last = incident.history[-1]
    assert (last.from_status, last.trigger, last.reason) == ("VERIFYING", "escalate", "applied-revision-changed")

    advance_clock(timedelta(minutes=5))
    call_command("run_worker", once=True)
    assert len(stream(incident_id)) == len(events), "a held recovery is not polled again"


def test_a_move_the_table_does_not_allow_is_a_conflict_and_appends_nothing(provider_wire):
    sre = signed_in("on-call-sre", "sre")
    incident = start(sre, reasoning_mode="baseline")
    url = "/incidents/" + incident["id"]
    call_command("run_worker", once=True)
    finding = sre.get(url).json()
    assert (finding["status"], finding["phase"]) == ("ATTRIBUTED", "AWAITING_REVIEW")
    decline = {"decision": "decline", "rationale": "The evidence does not support it.",
               "finding_revision": finding["finding_revision"], "evidence_digest": finding["evidence_digest"]}

    # A resolved incident cannot go back to a reviewer: the table has no such row.
    HandoffIncident.objects.filter(pk=incident["id"]).update(state="CLOSED")
    events, receipts = EventRecord.objects.count(), HandoffReceipt.objects.count()
    refused = command(sre, url + "/attribution", "decline", **decline)
    assert refused.status_code == 409, refused.content
    assert refused.json()["error"] == "invalid-transition"
    assert "CLOSED (RESOLVED)" in refused.json()["message"]
    assert (EventRecord.objects.count(), HandoffReceipt.objects.count()) == (events, receipts)
    unchanged = HandoffIncident.objects.get(pk=incident["id"])
    assert unchanged.state == "CLOSED" and unchanged.review is None
    assert unchanged.jobs.filter(status="superseded").count() == 0

    # The refusal was not kept under its key: the same request is accepted once the move is allowed.
    HandoffIncident.objects.filter(pk=incident["id"]).update(state="AWAITING_REVIEW")
    accepted = command(sre, url + "/attribution", "decline", **decline)
    assert accepted.status_code == 202, accepted.content
    assert (accepted.json()["status"], accepted.json()["phase"]) == ("NEEDS_REVIEW", "NEEDS_REVIEW")
    assert not accepted.json()["receipt"]["replayed"]
    assert_stream_rebuilds_to_the_row(incident["id"])


def test_responses_and_events_carry_the_status_and_the_phase(provider_wire):
    sre = signed_in("on-call-sre", "sre")
    started = start(sre, reasoning_mode="baseline")
    assert (started["status"], started["phase"], started["state"]) == ("ATTRIBUTING", "INVESTIGATING", "INVESTIGATING")
    opening = started["history"][0]["payload"]["lifecycle"]
    assert (opening["status"], opening["phase"]) == ("ATTRIBUTING", "INVESTIGATING")
    assert opening["moves"] == [{
        "from_phase": None, "to_phase": "INVESTIGATING", "reason": "", "opened": True,
        "steps": [{"trigger": "start_attribution", "from_status": "DETECTED", "to_status": "ATTRIBUTING"}],
    }]
    listed, = sre.get("/incidents").json()["items"]
    assert (listed["status"], listed["phase"], listed["state"]) == ("ATTRIBUTING", "INVESTIGATING", "INVESTIGATING")
    page = sre.get("/operator/" + started["id"]).content.decode()
    assert "<dt>Status</dt><dd>ATTRIBUTING</dd>" in page and "<dt>State</dt><dd>INVESTIGATING</dd>" in page

    call_command("run_worker", once=True)

    # No status says "not an incident": the phase is reported with no status at all.
    response = command(sre, "/incidents", "quiet", dataset_id="advanced/scenario-J")
    assert response.status_code == 202, response.content
    quiet = response.json()
    call_command("run_worker", once=True)
    saved = sre.get("/incidents/" + quiet["id"]).json()
    assert (saved["status"], saved["phase"], saved["state"]) == (None, "NO_INCIDENT", "NO_INCIDENT")
    assert saved["history"][-1]["payload"]["lifecycle"] == {
        "status": None, "phase": "NO_INCIDENT",
        "moves": [{"from_phase": "INVESTIGATING", "to_phase": "NO_INCIDENT", "reason": "no_incident", "steps": []}],
    }
    incident, phase = replay(quiet["id"], stream(quiet["id"]))
    assert (incident.status, phase) == (Status.ATTRIBUTING, "NO_INCIDENT")
