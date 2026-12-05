"""A rules investigation goes from a named review to a checked, deterministic proposal:
no model is asked, and a plan that is not a revert is an escalation with its reason."""
from dataclasses import replace

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from adapters.persistence import handoff
from adapters.persistence.models import ControlledRecovery, EventRecord, HandoffIncident, HandoffReceipt
from config.container import container
from tests.integration.test_investigator_handoff import command, provider_wire, signed_in  # noqa: F401
from tests.integration.test_lifecycle_wiring import assert_stream_rebuilds_to_the_row, moves


pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]

REVERT = "advanced/scenario-I"       # a configuration change with a valid previous value
NO_REVERT = "advanced/scenario-L"    # a dependency failure: there is nothing to revert
TO_PROPOSAL = [(None, "INVESTIGATING"), ("INVESTIGATING", "AWAITING_REVIEW"), ("AWAITING_REVIEW", "PLANNING"),
               ("PLANNING", "PROPOSED")]


def investigate(sre, dataset_id):
    response = command(sre, "/incidents", "start", dataset_id=dataset_id)
    assert response.status_code == 202, response.content
    started = response.json()
    assert (started["state"], started["investigation_mode"]) == ("INVESTIGATING", "rules")
    call_command("run_worker", once=True)
    url = "/incidents/" + started["id"]
    found = sre.get(url).json()
    assert found["state"] == "AWAITING_REVIEW", found["jobs"]
    assert found["finding"]["provider"] == {"adapter": "rules", "tokens_used": 0}
    return url, found


def review(client, url, found, key="review", **body):
    body.setdefault("decision", "confirm")
    return command(client, url + "/attribution", key, finding_revision=found["finding_revision"],
                   evidence_digest=found["evidence_digest"], **body)


def confirm_and_plan(sre, url, found):
    accepted = review(sre, url, found)
    assert accepted.status_code == 202, accepted.content
    planning = accepted.json()
    assert (planning["state"], planning["status"], planning["proposal"]) == ("PLANNING", "PLANNING", None)
    assert [(job["task"], job["status"]) for job in planning["jobs"]] == [
        ("investigator", "finished"), ("planner", "queued")]
    assert planning["history"][-1]["type"] == "finding_reviewed"
    call_command("run_worker", once=True)
    return sre.get(url).json()


def assert_not_releasable(url, saved, monkeypatch, tmp_path):
    """The release route opens a pull request for corrected Case A only: a rules proposal,
    revert or escalation, is refused there and nothing is recorded."""
    platform = signed_in("platform-engineer", "platform")
    release = {"plan_revision": saved["finding_revision"], "plan_digest": saved["proposal_digest"]}
    before = EventRecord.objects.count(), HandoffReceipt.objects.count()
    for root, code in ((None, "recovery-disabled"), (tmp_path / "target", "target-out-of-scope")):
        monkeypatch.setattr(settings, "CONTROLLED_RECOVERY_ROOT", root)
        refused = command(platform, url + "/actions", f"release-{code}", **release)
        assert refused.status_code == 409 and refused.json()["error"] == code, refused.content
    assert (EventRecord.objects.count(), HandoffReceipt.objects.count()) == before
    assert not ControlledRecovery.objects.exists()
    after = platform.get(url).json()
    assert (after["state"], after["proposal"], after["recovery"]) == ("PROPOSED", saved["proposal"], None)
    assert not after["controlled_recovery_enabled"]
    assert b"Open recovery PR" not in platform.get(url.replace("/incidents/", "/operator/", 1)).content


def test_a_confirmed_rules_finding_becomes_a_revert_proposal_without_a_hosted_call(provider_wire, monkeypatch, tmp_path):
    sre = signed_in("oncall-sre", "sre")
    url, found = investigate(sre, REVERT)
    cause = found["diagnosis"]["attribution"]["cause"]
    assert found["finding"]["change_ids"] == [field["change_id"] for field in cause["fields"]]

    saved = confirm_and_plan(sre, url, found)
    proposal = saved["proposal"]
    assert (saved["state"], saved["status"], saved["phase"]) == ("PROPOSED", "AWAITING_APPROVAL", "PROPOSED")
    assert (proposal["status"], proposal["action"]) == ("proposal", "open_revert_pr")
    assert proposal["target"] == cause["object"]
    assert proposal["provider"] == {"adapter": "rules", "tokens_used": 0}
    assert proposal["finding_revision"] == saved["finding_revision"] == 1
    assert proposal["review"] == saved["review"] and saved["review"]["decision"] == "confirm"
    assert proposal["evidence_digest"] == saved["evidence_digest"] == found["evidence_digest"]
    assert proposal["evidence_ids"] == found["finding"]["evidence_ids"]
    assert proposal["change_ids"] == found["finding"]["change_ids"]
    assert [(change["change_id"], change["field"], change["from_value"], change["to_value"], change["base_revision"])
            for change in proposal["patch"]] == [
        (field["change_id"], field["field"], field["current_value"], field["previous_value"], field["commit_sha"])
        for field in cause["fields"]]
    assert len(saved["proposal_digest"]) == 64
    assert saved["evidence"] == found["evidence"] and saved["diagnosis"] == found["diagnosis"]

    # The plan is the one the diagnosis endpoint shows for the same evidence at the same cutoff.
    shown = sre.get(f"/api/datasets/{REVERT}/diagnosis").json()
    assert shown["decision_time"] == saved["cutoff"] and shown["proposal"]["adapter"] == "rules"
    same = ("ladder_level", "action", "target", "field", "to_value", "additional_changes", "rationale")
    assert {key: proposal["plan"][key] for key in same} == {key: shown["proposal"]["plan"][key] for key in same}
    assert proposal["summary"] == proposal["plan"]["rationale"]

    # Recorded like the hosted planner records its result.
    assert [event["type"] for event in saved["history"]] == [
        "investigation_queued", "reasoning_started", "reasoning_finished",
        "finding_reviewed", "reasoning_started", "reasoning_finished",
    ]
    begun, finished = saved["history"][-2:]
    assert begun["actor"] == finished["actor"] == "planner"
    assert (begun["payload"]["adapter"], begun["payload"]["reserved_tokens"]) == ("rules", 0)
    assert finished["payload"]["task"] == "planner" and finished["payload"]["input_revision"] == 1
    assert {**finished["payload"]["result"], "review": saved["review"],
            "evidence_digest": saved["evidence_digest"]} == proposal
    assert finished["payload"]["lifecycle"] == {
        "status": "AWAITING_APPROVAL", "phase": "PROPOSED",
        "moves": [{"from_phase": "PLANNING", "to_phase": "PROPOSED", "reason": "", "steps": [
            {"trigger": "request_approval", "from_status": "PLANNING", "to_status": "AWAITING_APPROVAL"}]}],
    }
    assert [(job["task"], job["status"], job["attempts"]) for job in saved["jobs"]] == [
        ("investigator", "finished", 1), ("planner", "finished", 1)]
    _, events = assert_stream_rebuilds_to_the_row(saved["id"])
    assert moves(events) == TO_PROPOSAL

    # The accepted review is returned again under its key, and nothing is planned twice.
    again = review(sre, url, found)
    assert again.status_code == 200 and again.json()["receipt"]["replayed"]
    assert again.json()["proposal"] == proposal
    call_command("run_worker", once=True)
    assert len(sre.get(url).json()["history"]) == len(saved["history"])

    page = sre.get(url.replace("/incidents/", "/operator/", 1)).content.decode()
    assert "open_revert_pr" in page and cause["fields"][0]["field"] in page
    assert_not_releasable(url, saved, monkeypatch, tmp_path)
    assert not provider_wire


def test_a_confirmed_finding_without_a_revert_candidate_is_proposed_as_an_escalation(provider_wire, monkeypatch, tmp_path):
    sre = signed_in("oncall-sre", "sre")
    url, found = investigate(sre, NO_REVERT)
    assert found["finding"]["change_ids"] == []

    saved = confirm_and_plan(sre, url, found)
    proposal = saved["proposal"]
    assert (saved["state"], saved["status"]) == ("PROPOSED", "AWAITING_APPROVAL")
    assert (proposal["status"], proposal["action"]) == ("proposal", "escalate")
    assert proposal["plan"]["ladder_level"] == "escalate"
    assert proposal["patch"] == [] and proposal["change_ids"] == []
    assert proposal["summary"] == proposal["plan"]["rationale"]
    assert "no configuration change to revert" in proposal["summary"]
    assert proposal["evidence_ids"] == found["finding"]["evidence_ids"]
    assert proposal["provider"] == {"adapter": "rules", "tokens_used": 0}
    assert proposal["review"] == saved["review"]
    assert saved["history"][-1]["type"] == "reasoning_finished" and saved["history"][-1]["actor"] == "planner"
    _, events = assert_stream_rebuilds_to_the_row(saved["id"])
    assert moves(events) == TO_PROPOSAL

    page = sre.get(url.replace("/incidents/", "/operator/", 1)).content.decode()
    assert "escalate" in page and "no configuration change to revert" in page
    assert "Proposed patch" not in page
    assert_not_releasable(url, saved, monkeypatch, tmp_path)
    assert not provider_wire


def test_the_finding_states_that_no_owner_is_established(provider_wire):
    sre = signed_in("oncall-sre", "sre")
    url, found = investigate(sre, REVERT)
    assert found["finding"]["owner"] is None
    stated = [gap for gap in found["gaps"] if "owner not established" in gap]
    assert len(stated) == 1
    page = sre.get(url.replace("/incidents/", "/operator/", 1)).content.decode()
    assert stated[0] in page and "Proposed owner" not in page
    assert stated[0] in confirm_and_plan(sre, url, found)["post_incident_review"]["unknowns"]


def test_a_correction_to_changes_the_diagnosis_did_not_attribute_is_escalated(provider_wire):
    sre = signed_in("oncall-sre", "sre")
    url, found = investigate(sre, REVERT)
    finding = {key: value for key, value in found["finding"].items() if key != "provider"}
    other = next(row["id"] for row in found["evidence"]
                 if row["kind"] == "change" and row["id"] not in finding["change_ids"])
    cited = [item for item in finding["evidence_ids"] if item not in finding["change_ids"]] + [other]
    correction = {**finding, "summary": "The reviewer names another change.", "change_ids": [other],
                  "evidence_ids": cited}
    accepted = review(sre, url, found, decision="correct", correction=correction, rationale="Another change fits.")
    assert accepted.status_code == 202, accepted.content
    assert (accepted.json()["state"], accepted.json()["finding_revision"]) == ("PLANNING", 2)
    call_command("run_worker", once=True)

    saved = sre.get(url).json()
    proposal = saved["proposal"]
    assert saved["state"] == "PROPOSED" and proposal["action"] == "escalate"
    assert "did not attribute" in proposal["summary"]
    assert other in proposal["summary"] and finding["change_ids"][0] in proposal["summary"]
    assert proposal["patch"] == [] and proposal["evidence_ids"] == cited
    assert proposal["finding_revision"] == saved["review"]["finding_revision"] == 2
    assert proposal["review"]["decision"] == "correct"
    assert_stream_rebuilds_to_the_row(saved["id"])
    assert not provider_wire


def test_a_correction_that_keeps_the_attributed_change_is_planned_at_its_new_revision(provider_wire):
    sre = signed_in("oncall-sre", "sre")
    url, found = investigate(sre, REVERT)
    finding = {key: value for key, value in found["finding"].items() if key != "provider"}
    correction = {**finding, "summary": "The pending-request limit bound first."}
    accepted = review(sre, url, found, decision="correct", correction=correction, rationale="Clarified the order.")
    assert accepted.status_code == 202, accepted.content
    call_command("run_worker", once=True)

    saved = sre.get(url).json()
    assert saved["state"] == "PROPOSED" and saved["proposal"]["action"] == "open_revert_pr"
    assert saved["proposal"]["finding_revision"] == saved["finding_revision"] == 2
    assert saved["proposal"]["change_ids"] == finding["change_ids"]
    assert [job["task"] for job in saved["jobs"]] == ["investigator", "planner"]

    # A later correction replaces the proposal: the plan is made again for the new revision.
    second = {**finding, "summary": "The pending-request limit bound first, before the pool."}
    amended = review(sre, url, saved, key="amend", decision="correct", correction=second, rationale="Reworded.")
    assert amended.status_code == 202, amended.content
    assert (amended.json()["state"], amended.json()["proposal"]) == ("PLANNING", None)
    call_command("run_worker", once=True)
    final = sre.get(url).json()
    assert final["state"] == "PROPOSED" and final["proposal"]["finding_revision"] == 3
    assert final["proposal"]["plan"]["idempotency_key"] == saved["proposal"]["plan"]["idempotency_key"]
    _, events = assert_stream_rebuilds_to_the_row(final["id"])
    assert moves(events) == [*TO_PROPOSAL, ("PROPOSED", "PLANNING"), ("PLANNING", "PROPOSED")]
    assert not provider_wire


def test_a_rules_plan_that_fails_the_output_check_is_recorded_and_waits_for_a_reviewer(provider_wire, monkeypatch):
    sre = signed_in("oncall-sre", "sre")
    url, found = investigate(sre, REVERT)
    assert review(sre, url, found).status_code == 202
    box = container()
    narrowed = replace(box, ports=replace(box.ports, allowed_actions=("apply_simulated_action",)))
    monkeypatch.setattr(handoff, "container", lambda: narrowed)
    call_command("run_worker", once=True)

    saved = sre.get(url).json()
    assert (saved["state"], saved["status"]) == ("NEEDS_REVIEW", "NEEDS_REVIEW")
    assert saved["proposal"] is None and saved["proposal_digest"] is None
    last = saved["history"][-1]
    assert (last["type"], last["actor"]) == ("reasoning_finished", "planner")
    result = last["payload"]["result"]
    assert result["status"] == "plan_rejected" and result["provider"]["adapter"] == "rules"
    assert [(item["layer"], item["code"]) for item in result["violations"]] == [("tool", "action-not-allowed")]
    assert last["payload"]["lifecycle"]["moves"][0]["reason"] == "plan_rejected"
    assert saved["jobs"][-1]["task"] == "planner" and saved["jobs"][-1]["status"] == "finished"
    _, events = assert_stream_rebuilds_to_the_row(saved["id"])
    assert moves(events)[-1] == ("PLANNING", "NEEDS_REVIEW")
    assert not provider_wire and not ControlledRecovery.objects.exists()


def test_a_stopped_incident_holds_the_rules_planner_until_it_is_resumed(provider_wire):
    sre = signed_in("oncall-sre", "sre")
    url, found = investigate(sre, REVERT)
    assert review(sre, url, found).status_code == 202
    stop = dict(active=True, version=0, rationale="Hold the plan for a look.")
    assert command(sre, url + "/takeover", "stop", **stop).json()["effective_stop"] is True
    assert handoff.process_one(incident_id=found["id"]) is False
    held = sre.get(url).json()
    assert held["state"] == "PLANNING" and held["proposal"] is None
    resume = dict(active=False, version=1, rationale="Continue.")
    assert command(sre, url + "/takeover", "resume", **resume).json()["effective_stop"] is False
    assert handoff.process_one(incident_id=found["id"]) is True
    assert sre.get(url).json()["state"] == "PROPOSED"
    assert not provider_wire


def test_a_rules_incident_reviewed_before_planning_existed_is_planned_on_its_next_correction(provider_wire):
    sre = signed_in("oncall-sre", "sre")
    url, found = investigate(sre, REVERT)
    with transaction.atomic():      # what a confirmation recorded before the rules planner existed
        row = HandoffIncident.objects.select_for_update().get(pk=found["id"])
        handoff.change_phase(row, "REVIEWED")
        row.review = {"actor": "earlier-sre", "role": "sre", "decision": "confirm", "rationale": "",
                      "finding_revision": 1, "evidence_digest": row.evidence_digest,
                      "reviewed_at": timezone.now().isoformat()}
        row.save(update_fields=["state", "review"])
        handoff._record(row, "finding_reviewed", "earlier-sre", {**row.review, "finding": row.finding})
    resting = sre.get(url).json()
    assert (resting["state"], resting["status"], resting["proposal"]) == ("REVIEWED", "ATTRIBUTED", None)
    assert review(sre, url, resting, key="again").status_code == 409, "a review is already on record"

    finding = {key: value for key, value in resting["finding"].items() if key != "provider"}
    accepted = review(sre, url, resting, key="plan-it", decision="correct", correction=finding,
                      rationale="Plan the reviewed finding.")
    assert accepted.status_code == 202, accepted.content
    assert accepted.json()["state"] == "PLANNING"
    call_command("run_worker", once=True)
    saved = sre.get(url).json()
    assert saved["state"] == "PROPOSED" and saved["proposal"]["action"] == "open_revert_pr"
    _, events = assert_stream_rebuilds_to_the_row(saved["id"])
    assert moves(events) == [(None, "INVESTIGATING"), ("INVESTIGATING", "AWAITING_REVIEW"),
                             ("AWAITING_REVIEW", "REVIEWED"), ("REVIEWED", "PLANNING"), ("PLANNING", "PROPOSED")]
    assert not provider_wire
