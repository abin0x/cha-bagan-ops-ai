"""The release command evaluates the safety chain at the moment it is sent.

Only corrected Case A reaches the controlled target, so these tests run on it; the
emergency hold (F) and the controller conflict (G) are exercised at the chain level in
tests/replay/test_safety_datasets.py and tests/replay/test_safety_gate.py."""
import pytest
from django.core.management import call_command

from adapters.persistence.models import ControlledRecovery
from config.container import Container
from tests.integration.test_controlled_recovery import h2_body, release_proposal, target  # noqa: F401
from tests.integration.test_investigator_handoff import command, provider_wire, signed_in, start  # noqa: F401
from tests.safety_support import shipped_policy

pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]

HOLDS = ["human_recency", "self_heal"]


def proposed_incident():
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    incident = start(sre)
    url = "/incidents/" + incident["id"]
    call_command("run_worker", once=True)
    reviewed = sre.get(url).json()
    assert command(sre, url + "/attribution", "h1", decision="confirm", finding_revision=reviewed["finding_revision"],
                   evidence_digest=reviewed["evidence_digest"]).status_code == 202
    call_command("run_worker", once=True)
    proposed = platform.get(url).json()
    assert proposed["state"] == "PROPOSED", proposed["jobs"]
    body = {"plan_revision": proposed["finding_revision"], "plan_digest": proposed["proposal_digest"]}
    return platform, url, proposed, body


def history(client, url, kind):
    return [entry for entry in client.get(url).json()["history"] if entry["type"] == kind]


@pytest.fixture
def policy(monkeypatch):
    def use(**sections):
        changed = shipped_policy(**sections)
        monkeypatch.setattr(Container, "safety_policy", lambda self: changed)
    return use


def test_a_held_release_is_refused_audited_and_not_kept_then_applies_once_when_acknowledged(target, provider_wire):
    platform, url, proposed, body = proposed_incident()
    shown = proposed["release_safety"]
    assert [hold["guard"] for hold in shown["clearable"]] == HOLDS
    assert shown["deciding_guard"] == "human_recency"

    held = command(platform, url + "/actions", "release", **body)
    assert held.status_code == 409
    refusal = held.json()
    assert refusal["error"] == "recent-human-change" and refusal["clearable_holds"] == HOLDS
    assert any("minutes" in reason for reason in refusal["reasons"])
    assert platform.get("/commands/release").status_code == 404
    audited, = history(platform, url, "controlled_release_refused")
    assert audited["payload"]["error"] == "recent-human-change" and audited["actor"] == "platform-engineer"
    assert platform.get(url).json()["state"] == "PROPOSED"

    accepted = command(platform, url + "/actions", "release", **body, acknowledged_holds=HOLDS)
    assert accepted.status_code == 202, accepted.content
    assert accepted.json()["state"] == "PREPARING_PR"
    requested, = history(platform, url, "controlled_pr_requested")
    safety = requested["payload"]["safety"]
    assert safety["cleared_holds"] == HOLDS
    assert (safety["cleared_by"], safety["cleared_role"]) == ("platform-engineer", "platform")
    assert [guard["guard"] for guard in safety["guards"] if guard["acknowledged"]] == HOLDS

    replay = command(platform, url + "/actions", "release", **body, acknowledged_holds=HOLDS)
    assert replay.status_code == 200 and replay.json()["receipt"]["replayed"]
    assert ControlledRecovery.objects.count() == 1
    assert len(history(platform, url, "controlled_pr_requested")) == 1


def test_an_acknowledgement_from_a_role_that_may_not_clear_the_hold_is_forbidden(target, provider_wire, policy):
    platform, url, _, body = proposed_incident()
    policy(human_recency={"cleared_by": ["sre"]})
    response = command(platform, url + "/actions", "release", **body, acknowledged_holds=HOLDS)
    assert response.status_code == 403 and response.json()["error"] == "forbidden"
    assert platform.get("/commands/release").status_code == 404
    assert platform.get(url).json()["state"] == "PROPOSED"
    assert history(platform, url, "controlled_release_refused")[0]["payload"]["error"] == "forbidden"


def test_a_refusal_is_not_cleared_by_an_acknowledgement(target, provider_wire, policy):
    platform, url, _, body = proposed_incident()
    policy(blast_radius={"max_fields": 1})
    response = command(platform, url + "/actions", "release", **body, acknowledged_holds=HOLDS)
    assert response.status_code == 409
    assert (response.json()["error"], response.json()["deciding_guard"]) == ("blast-radius", "blast_radius")
    assert ControlledRecovery.objects.count() == 0
    assert platform.get("/commands/release").status_code == 404


def test_holds_that_changed_between_display_and_command_are_stale(target, provider_wire, policy):
    platform, url, proposed, body = proposed_incident()
    assert [hold["guard"] for hold in proposed["release_safety"]["clearable"]] == HOLDS
    policy(human_recency={"window": "5m"})
    response = command(platform, url + "/actions", "release", **body, acknowledged_holds=HOLDS)
    assert response.status_code == 409
    assert response.json()["error"] == "stale-revision" and response.json()["clearable_holds"] == ["self_heal"]
    assert platform.get("/commands/release").status_code == 404
    again = command(platform, url + "/actions", "release", **body, acknowledged_holds=["self_heal"])
    assert again.status_code == 202, again.content


def test_the_operator_page_shows_one_checkbox_per_active_hold(target, provider_wire):
    platform, url, _, _ = proposed_incident()
    page = platform.get(url.replace("/incidents/", "/operator/")).content.decode()
    for hold in HOLDS:
        assert f'name="acknowledged_holds" value="{hold}"' in page


def test_the_review_records_what_the_chain_says_at_that_moment(target, provider_wire):
    platform, url, _, _ = proposed_incident()
    reviewed, = history(platform, url, "finding_reviewed")
    safety = reviewed["payload"]["safety"]
    assert safety["evaluated"] is True and safety["deciding_guard"] == "human_recency"
    assert safety["clearable_holds"] == HOLDS and len(safety["guards"]) == 8


def test_h2_keeps_the_release_acknowledgement_and_records_the_chain(target, provider_wire):
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    _, url, pr = release_proposal(sre, platform)
    approved = command(platform, url + "/approvals", "h2", **h2_body(pr))
    assert approved.status_code == 202, approved.content
    event, = history(platform, url, "h2_merge_approved")
    safety = event["payload"]["safety"]
    assert safety["outcome"] == "proceed" and safety["cleared_holds"] == HOLDS
    assert (safety["cleared_by"], safety["cleared_role"]) == ("platform-engineer", "platform")


def test_h2_is_refused_when_a_hold_appeared_since_the_release(target, provider_wire, policy):
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    _, url, pr = release_proposal(sre, platform)
    policy(emergency={"pattern": "^"})          # every commit message now reads as an emergency
    refused = command(platform, url + "/approvals", "h2", **h2_body(pr))
    assert refused.status_code == 409 and refused.json()["error"] == "emergency-change"
    assert "emergency" in refused.json()["clearable_holds"]
    assert platform.get("/commands/h2").status_code == 404
    assert platform.get(url).json()["state"] == "AWAITING_H2"
    assert history(platform, url, "h2_merge_refused")[0]["payload"]["error"] == "emergency-change"


def test_h2_is_refused_by_a_refusal_whatever_the_release_acknowledged(target, provider_wire, policy):
    sre = signed_in("on-call-sre", "sre")
    platform = signed_in("platform-engineer", "platform")
    _, url, pr = release_proposal(sre, platform)
    policy(blast_radius={"max_fields": 1})
    refused = command(platform, url + "/approvals", "h2", **h2_body(pr))
    assert refused.status_code == 409 and refused.json()["error"] == "blast-radius"
    assert platform.get("/commands/h2").status_code == 404
