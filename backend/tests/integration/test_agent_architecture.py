"""Run both agent roles with approved procedures through normal worker and operator endpoints."""
import json

import pytest
from django.contrib.auth.models import Group, Permission

from adapters.fixtures.evidence import build_packet
from adapters.persistence import handoff, lesson_encoder
from adapters.persistence.lesson_embedding import run_one
from adapters.persistence.lessons import import_candidate, transition
from core.domain.actions import ReasoningOutput


@pytest.mark.django_db
def test_incident_dispatches_only_role_guidance_and_displays_receipts(client, django_user_model, monkeypatch, settings):
    # The encoder smoke tests cover real weights. Here a constant vector fixes ranking order on any test host.
    monkeypatch.setattr(lesson_encoder, "validate_length", lambda text: None)
    monkeypatch.setattr(lesson_encoder, "encode", lambda text: [1.0] + [0.0] * 383)
    settings.LESSON_RETRIEVAL_MODE = "on"
    dataset = "corrected/scenario-A"
    packet = build_packet(dataset)
    reviewer = django_user_model.objects.create_user(username="lesson-reviewer")
    reviewer.groups.add(Group.objects.create(name="sre"))
    reviewer.user_permissions.add(Permission.objects.get(codename="promote_lesson"))
    ids = {}
    for role, kind in (("luna", "diagnostic"), ("planner", "verification")):
        document = {"key": kind, "version": 1, "scope": packet["scope"], "policy": packet["learning_policy"],
                    "protocol": "*", "kind": kind, "source_incident": "other-incident", "source_family": "reviewed",
                    "triggers": ["impact:errors"], "exclusions": [], "title": "Payment overflow",
                    "suggested_check": "Verify caller-side overflow against eligible payments."}
        version = import_candidate(document, reviewer)
        transition(kind, 1, "approved", reviewer, "Replayed with matching and incompatible incidents.")
        if settings.LESSON_VECTOR_ENABLED:
            assert run_one()
        ids[role] = "lesson:" + str(version.pk)
    client.force_login(reviewer)
    admission = client.post("/incidents", {"dataset_id": dataset}, content_type="application/json",
                            HTTP_IDEMPOTENCY_KEY="architecture-walkthrough")
    assert admission.status_code == 202, admission.content
    identity = admission.json()["id"]
    finding = json.loads((settings.BASE_DIR / "tests/acceptance/routing-trials.json").read_text())["responses"]["finding"]
    stages = []

    class RecordedProvider:
        def propose(self, request):
            stage = request.context["routing_stage"]
            stages.append(stage)
            assert [row["lesson_version_id"] for row in request.context["guidance"]] == [ids[stage]]
            assert all(row["id"] != ids[stage] for row in request.context["evidence"])
            output = finding if stage == "luna" else {
                "action": "propose_revert", "status": "proposal", "target": "ledger-service",
                "summary": "Restore the two applied ledger pool limits.", "change_ids": finding["change_ids"],
                "evidence_ids": finding["evidence_ids"], "missing_evidence": "",
                "expected_signal": "Caller overflow falls.", "verification": "Observe covered payment windows.",
                "rollback": "Escalate if payments continue failing."}
            return ReasoningOutput("recorded", True, json.dumps(output), model=stage, input_tokens=19,
                                   output_tokens=5, tokens_used=24, usage_status="measured")
    provider = RecordedProvider()
    assert handoff.process_one(incident_id=identity, provider=provider)
    assert handoff.process_one(incident_id=identity, provider=provider)
    assert stages == ["luna", "planner"]
    data = client.get(f"/incidents/{identity}").json()
    assert data["state"] == "PROPOSED" and data["review"] is None
    assert data["scorecard"]["known_tokens"] == 48 and data["scorecard"]["verified_recoveries"] == 0
    assert [row["delivered_lesson_ids"] for row in data["scorecard"]["attempts"]] == [[ids[k]] for k in stages]
    assert len(data["lesson_lookups"]) == 2
    page = client.get(f"/operator/{identity}")
    assert page.status_code == 200 and b"Lesson retrieval history" in page.content and ids["planner"].encode() in page.content


@pytest.mark.django_db
def test_keyless_walkthrough_uses_the_real_worker_and_cannot_release_effects(client, django_user_model, monkeypatch, settings, tmp_path):
    from adapters.persistence import recovery

    def unexpected_provider_call(*args, **kwargs):
        pytest.fail("Scripted mode attempted an external model call")

    monkeypatch.setattr("adapters.reasoning.openai.request_response", unexpected_provider_call)
    settings.CONTROLLED_RECOVERY_ROOT = tmp_path
    user = django_user_model.objects.create_user(username="demo-operator")
    user.groups.add(Group.objects.create(name="sre"))
    client.force_login(user)
    result = client.post("/incidents", {"dataset_id": "corrected/scenario-A", "reasoning_mode": "scripted"},
                         content_type="application/json", HTTP_IDEMPOTENCY_KEY="keyless-demo")
    assert result.status_code == 202, result.content
    identity = result.json()["id"]
    for _ in range(3):
        assert handoff.process_one(incident_id=identity)
    projection = client.get(f"/incidents/{identity}").json()
    assert projection["state"] == "PROPOSED", projection["history"][-1]
    assert [r["stage"] for r in projection["scorecard"]["attempts"]] == ["luna", "sol", "planner"]
    assert all(r["adapter"] == "scripted" for r in projection["scorecard"]["attempts"])
    assert projection["admission"]["stage"] == "sol" and projection["review"] is None
    assert not projection["controlled_recovery_enabled"]
    with pytest.raises(handoff.HandoffError):
        recovery.release(identity, actor="engineer", role="platform", plan_revision=projection["finding_revision"],
                         plan_digest=projection["proposal_digest"], idempotency_key="scripted-release")
