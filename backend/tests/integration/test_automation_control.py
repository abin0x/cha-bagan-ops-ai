"""Verify that shared operator stops fence inference and new Git effects."""

import pytest
from django.core.management import call_command

from adapters.persistence import handoff
from adapters.persistence.models import EventRecord, ReasoningJob
from adapters.persistence.recovery import POLL_INTERVAL
from adapters.remediation.local_git import MAIN, _resolve
from tests.integration.test_controlled_recovery import advance_clock, h2_body, release_proposal, target
from tests.integration.test_investigator_handoff import command, provider_wire, signed_in, start


pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]


def set_control(client, url, active, version):
    return command(client, url, f"control-{version}", active=active, version=version,
                   rationale="Review the current plan")


def test_named_takeover_stops_a_queued_worker_and_limits_its_scope(provider_wire):
    sre = signed_in("sre-control", "sre")
    platform = signed_in("platform-control", "platform")
    incident_id = start(sre)["id"]
    other_start = command(sre, "/incidents", "other-start", dataset_id="corrected/scenario-A")
    assert other_start.status_code == 202
    other = other_start.json()["id"]
    url = f"/incidents/{incident_id}/takeover"
    assert set_control(platform, url, True, 0).status_code == 403
    assert set_control(sre, url, True, 0).json()["effective_stop"] is True
    assert set_control(sre, url, False, 0).status_code == 409
    assert handoff.process_one(incident_id=incident_id) is False
    assert ReasoningJob.objects.get(incident_id=incident_id).attempts == 0
    assert handoff.process_one(incident_id=other) is True
    assert set_control(sre, url, False, 1).json()["effective_stop"] is False
    assert handoff.process_one(incident_id=incident_id) is True
    assert tuple(EventRecord.objects.filter(stream_id=incident_id, type="operator_takeover_changed")
                 .values_list("actor", flat=True)) == ("sre-control", "sre-control")


def test_global_stop_holds_a_merge_and_resume_requires_new_h2(target, advance_clock, provider_wire):
    sre = signed_in("sre-control", "sre")
    platform = signed_in("platform-control", "platform")
    incident_id, incident, pr = release_proposal(sre, platform)
    assert command(platform, incident + "/approvals", "first-h2", **h2_body(pr)).status_code == 202
    control = "/control/kill-switch"
    assert set_control(sre, control, True, 0).json()["active"] is True
    call_command("run_worker", once=True)
    assert _resolve(target._repository(incident_id), MAIN) == pr["base_sha"]
    assert platform.get(incident).json()["recovery"]["hold_reason"] == "automation-paused"
    assert set_control(sre, control, False, 1).json()["active"] is False
    advance_clock(POLL_INTERVAL)
    call_command("run_worker", once=True)
    detail = platform.get(incident).json()
    assert detail["state"] == "AWAITING_H2"
    assert detail["recovery"]["grant"]["reason"] == "automation-control-changed"
    assert command(platform, incident + "/approvals", "fresh-h2", **h2_body(pr)).status_code == 202
    call_command("run_worker", once=True)
    assert _resolve(target._repository(incident_id), MAIN) != pr["base_sha"]
    assert EventRecord.objects.filter(stream_id=incident_id, type="controlled_pr_merged").count() == 1
