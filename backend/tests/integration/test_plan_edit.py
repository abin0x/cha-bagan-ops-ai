"""A person edits the proposed plan before its release; the edited plan is what runs.

The edit is kept with the plan as a correction (who, role, when, why, before and after),
the plan digest changes, the safety chain checks the edited values, and the release, the
pull request and H2 carry them. Only corrected Case A reaches the controlled target."""
import pytest
from django.core.management import call_command

from adapters.persistence.models import ControlledRecovery, HandoffIncident
from tests.integration.test_controlled_recovery import h2_body, target  # noqa: F401
from tests.integration.test_investigator_handoff import command, provider_wire, signed_in  # noqa: F401
from tests.integration.test_release_safety import HOLDS, history, proposed_incident

pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]

CONNECTIONS = "maxConnections"


def connections_field(proposal):
    """The field of the plan's patch that sets the connection limit, read from the plan."""
    field, = [item["field"] for item in proposal["patch"] if item["field"].endswith(CONNECTIONS)]
    return field


def edit_body(proposed, values, rationale="Keep headroom below the pre-incident limit."):
    return {"plan_revision": proposed["finding_revision"], "plan_digest": proposed["proposal_digest"],
            "values": values, "rationale": rationale}


def test_an_edited_plan_is_released_opened_as_a_pull_request_and_approved_with_its_edit_recorded(
        target, provider_wire):
    platform, url, proposed, old_release = proposed_incident()
    sre = signed_in("editing-sre", "sre")
    field = connections_field(proposed["proposal"])
    original = {item["field"]: item["to_value"] for item in proposed["proposal"]["patch"]}
    assert original[field] != "150"

    edited = command(sre, url + "/plan-edits", "edit", **edit_body(proposed, {field: "150"}))
    assert edited.status_code == 202, edited.content
    body = edited.json()
    assert body["state"] == "PROPOSED" and body["finding_revision"] == proposed["finding_revision"]
    assert body["proposal_digest"] != proposed["proposal_digest"]
    patch = {item["field"]: item["to_value"] for item in body["proposal"]["patch"]}
    assert patch == {**original, field: "150"}
    edit, = body["proposal"]["edits"]
    assert (edit["by"], edit["role"]) == ("editing-sre", "sre")
    assert edit["before"] == {field: original[field]} and edit["after"] == {field: "150"}
    assert edit["rationale"] == "Keep headroom below the pre-incident limit." and edit["at"]
    assert edit["previous_digest"] == proposed["proposal_digest"]
    event, = history(sre, url, "plan_edited")
    assert event["actor"] == "editing-sre"
    assert event["payload"]["correction"] == {key: edit[key] for key in ("by", "role", "at", "rationale", "before", "after")}
    assert event["payload"]["previous_digest"] == proposed["proposal_digest"]
    assert event["payload"]["digest"] == body["proposal_digest"]
    assert event["payload"]["safety"]["outcome"] == "hold"        # holds are left to the release

    # The page shows the holds of the edited plan, not a mismatch with the diagnosis.
    shown = platform.get(url).json()["release_safety"]
    assert [hold["guard"] for hold in shown["clearable"]] == HOLDS

    stale = command(platform, url + "/actions", "release-old", **old_release, acknowledged_holds=HOLDS)
    assert stale.status_code == 409 and stale.json()["error"] == "stale-revision"
    release = {"plan_revision": body["finding_revision"], "plan_digest": body["proposal_digest"],
               "acknowledged_holds": HOLDS}
    accepted = command(platform, url + "/actions", "release", **release)
    assert accepted.status_code == 202, accepted.content
    requested, = history(platform, url, "controlled_pr_requested")
    assert requested["payload"]["plan_digest"] == body["proposal_digest"]

    call_command("run_worker", once=True)
    opened = platform.get(url).json()
    assert opened["state"] == "AWAITING_H2", opened["recovery"]
    pr = opened["recovery"]["pr"]
    assert f"+        {CONNECTIONS}: 150" in pr["diff"]
    assert f"+        {CONNECTIONS}: {original[field]}" not in pr["diff"]

    approved = command(platform, url + "/approvals", "h2", **h2_body(pr))
    assert approved.status_code == 202, approved.content
    merge, = history(platform, url, "h2_merge_approved")
    assert merge["payload"]["safety"]["outcome"] == "proceed"
    call_command("run_worker", once=True)
    merged = platform.get(url).json()
    assert merged["state"] == "AWAITING_APPLY" and merged["recovery"]["ci"]["status"] == "passed"
    assert merged["proposal"]["edits"] == body["proposal"]["edits"]


def test_an_edit_to_an_illegal_rollback_target_is_refused_audited_and_not_kept(target, provider_wire):
    platform, url, proposed, _ = proposed_incident()
    field = connections_field(proposed["proposal"])
    refused = command(platform, url + "/plan-edits", "edit-zero", **edit_body(proposed, {field: "0"}))
    assert refused.status_code == 409
    assert (refused.json()["error"], refused.json()["deciding_guard"]) == ("invalid-rollback-target", "rollback_target")
    audited, = history(platform, url, "plan_edit_refused")
    assert audited["payload"]["error"] == "invalid-rollback-target" and audited["actor"] == "platform-engineer"
    assert audited["payload"]["values"] == {field: "0"}
    unchanged = platform.get(url).json()
    assert unchanged["proposal"] == proposed["proposal"] and unchanged["proposal_digest"] == proposed["proposal_digest"]
    assert not history(platform, url, "plan_edited")
    assert platform.get("/commands/edit-zero").status_code == 404


def test_an_edit_is_forbidden_to_a_role_that_may_not_approve_the_plan(target, provider_wire):
    _, url, proposed, _ = proposed_incident()
    owner = signed_in("payments-owner", "owner:payments-api")
    field = connections_field(proposed["proposal"])
    response = command(owner, url + "/plan-edits", "edit", **edit_body(proposed, {field: "150"}))
    assert response.status_code == 403 and response.json()["error"] == "forbidden"


def test_an_edit_names_only_fields_of_the_plan_and_changes_at_least_one(target, provider_wire):
    platform, url, proposed, _ = proposed_incident()
    field = connections_field(proposed["proposal"])
    current = next(item["to_value"] for item in proposed["proposal"]["patch"] if item["field"] == field)
    unknown = command(platform, url + "/plan-edits", "unknown", **edit_body(proposed, {"spec.replicas": "3"}))
    assert unknown.status_code == 422 and unknown.json()["error"] == "invalid-field"
    same = command(platform, url + "/plan-edits", "same", **edit_body(proposed, {field: current}))
    assert same.status_code == 422 and same.json()["error"] == "invalid-field"
    blank = command(platform, url + "/plan-edits", "blank", **edit_body(proposed, {field: "150"}, rationale=" "))
    assert blank.status_code == 422
    stale = command(platform, url + "/plan-edits", "stale",
                    **{**edit_body(proposed, {field: "150"}), "plan_digest": "0" * 64})
    assert stale.status_code == 409 and stale.json()["error"] == "stale-revision"
    assert not history(platform, url, "plan_edited")


def test_the_same_key_replays_the_edit_once(target, provider_wire):
    platform, url, proposed, _ = proposed_incident()
    field = connections_field(proposed["proposal"])
    body = edit_body(proposed, {field: "150"})
    first = command(platform, url + "/plan-edits", "edit", **body)
    assert first.status_code == 202, first.content
    replay = command(platform, url + "/plan-edits", "edit", **body)
    assert replay.status_code == 200 and replay.json()["receipt"]["replayed"]
    assert len(history(platform, url, "plan_edited")) == 1
    assert len(replay.json()["proposal"]["edits"]) == 1
    receipt = platform.get("/commands/edit?route=plan-edits").json()
    assert receipt["command"] == "plan_edit" and receipt["event_type"] == "plan_edited"


def test_a_released_plan_can_no_longer_be_edited(target, provider_wire):
    platform, url, proposed, release = proposed_incident()
    assert command(platform, url + "/actions", "release", **release, acknowledged_holds=HOLDS).status_code == 202
    field = connections_field(proposed["proposal"])
    late = command(platform, url + "/plan-edits", "late", **edit_body(proposed, {field: "150"}))
    assert late.status_code == 409 and late.json()["error"] == "invalid-transition"
    assert ControlledRecovery.objects.count() == 1


def test_the_incident_autonomy_level_is_part_of_every_release_check(target, provider_wire):
    platform, url, proposed, release = proposed_incident()
    HandoffIncident.objects.filter(pk=proposed["id"]).update(autonomy_level="L0")
    refused = command(platform, url + "/actions", "release", **release, acknowledged_holds=HOLDS)
    assert refused.status_code == 409, refused.content
    assert (refused.json()["error"], refused.json()["deciding_guard"]) == ("autonomy-level", "autonomy")
    audited, = history(platform, url, "controlled_release_refused")
    assert audited["payload"]["error"] == "autonomy-level"
    assert platform.get("/commands/release").status_code == 404
    assert ControlledRecovery.objects.count() == 0
    assert platform.get(url).json()["state"] == "PROPOSED"


def test_the_operator_page_edits_the_plan_and_lists_the_recorded_edit(target, provider_wire):
    from django.conf import settings

    platform, url, proposed, _ = proposed_incident()
    page_url = url.replace("/incidents/", "/operator/")
    page = platform.get(page_url).content.decode()
    field = connections_field(proposed["proposal"])
    assert 'action="' + page_url + '/plan-edits"' in page
    assert f'name="value:{field}"' in page and f'name="current:{field}"' in page
    form = {
        "csrfmiddlewaretoken": platform.cookies[settings.CSRF_COOKIE_NAME].value, "idempotency_key": "form-edit",
        "plan_revision": str(proposed["finding_revision"]), "plan_digest": proposed["proposal_digest"],
        "rationale": "Halve the restored limit for this rollout.",
    }
    for item in proposed["proposal"]["patch"]:
        form["current:" + item["field"]] = item["to_value"]
        form["value:" + item["field"]] = "150" if item["field"] == field else item["to_value"]
    response = platform.post(page_url + "/plan-edits", form)
    assert response.status_code == 302, response.content
    edit, = platform.get(url).json()["proposal"]["edits"]
    assert edit["after"] == {field: "150"} and list(edit["before"]) == [field]
    shown = platform.get(page_url).content.decode()
    assert "Recorded plan edits" in shown and "Halve the restored limit for this rollout." in shown
