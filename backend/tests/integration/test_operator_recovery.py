"""API and form contracts for the named recovery roles."""
import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from django.urls import resolve

from entrypoints.api import handoff
from adapters.persistence import guarded
from entrypoints.api.templatetags import agent_trajectory


@pytest.fixture(autouse=True)
def no_trajectory(monkeypatch):
    """The page also reads the agent trajectory; these tests stub the incident and use no database."""
    monkeypatch.setattr(agent_trajectory, "load_trajectory", lambda store, incident_id: {"runs": [], "steps": []})
    monkeypatch.setattr(guarded, "route_options", lambda incident_id, services=None: {"error": "stubbed", "message": ""})


INCIDENT_ID = UUID("a14ccd99-426d-4a3b-801e-0613275e62d4")
API = f"/incidents/{INCIDENT_ID}"
PAGE = f"/operator/{INCIDENT_ID}"
BINDING = {
    "pr_id": "recovery-change",
    "repository": "controlled-git/payments",
    "target": "ledger-service",
    "plan_revision": 2,
    "base_sha": "a" * 40,
    "head_sha": "b" * 40,
    "diff_digest": "c" * 64,
}
H2_COMMAND = {"decision": "approve", "stage": "merge", **BINDING}


def _view(request, group):
    request.user = SimpleNamespace(
        is_authenticated=True,
        groups=SimpleNamespace(values_list=lambda *args, **kwargs: [group]),
        get_username=lambda: "named-operator",
    )
    route = resolve(request.path)
    return route.func(request, **route.kwargs)


def _post(rf, path, body, group="platform", key="h2-key"):
    request = rf.post(path, json.dumps(body), content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)
    return _view(request, group)


def _projection(state, recovery):
    return {
        "id": str(INCIDENT_ID), "dataset_id": "corrected/scenario-A", "scope": "payments-api",
        "state": state, "recovery": recovery, "controlled_recovery_enabled": True,
        "impact": {"failed": 4260, "eligible": 30000, "coverage": 1},
    }


def test_h2_renders_escaped_actual_diff_and_binds_every_pr_field(rf, monkeypatch):
    diff = "diff --git a/ledger.yml b/ledger.yml\n+ limit: <example>&"
    projection = _projection("AWAITING_H2", {"pr": {**BINDING, "diff": diff}})
    monkeypatch.setattr(handoff.handoff, "detail", lambda *args, **kwargs: dict(projection))

    platform_page = _view(rf.get(PAGE), "platform").content.decode()
    assert "diff --git a/ledger.yml b/ledger.yml" in platform_page
    assert "+ limit: &lt;example&gt;&amp;" in platform_page
    assert f'action="{PAGE}/approvals"' in platform_page
    for field, value in H2_COMMAND.items():
        assert f'name="{field}" value="{value}"' in platform_page
    assert "csrfmiddlewaretoken" in platform_page

    sre_page = _view(rf.get(PAGE), "sre").content.decode()
    assert "diff --git a/ledger.yml b/ledger.yml" in sre_page
    assert f'action="{PAGE}/approvals"' not in sre_page


def test_h2_parses_binding_and_derives_authority_from_session(rf, monkeypatch):
    approve = Mock(return_value={"id": str(INCIDENT_ID), "receipt": {"replayed": False}})
    monkeypatch.setattr(handoff.recovery, "approve_merge", approve)
    assert _post(rf, API + "/approvals", {**H2_COMMAND, "stage": "plan"}).status_code == 422
    assert _post(rf, API + "/approvals", {**H2_COMMAND, "plan_revision": True}).status_code == 422
    assert _post(rf, API + "/approvals", {**H2_COMMAND, "head_sha": ""}).status_code == 422
    assert _post(rf, API + "/approvals", {**H2_COMMAND, "idempotency_key": "different"}).status_code == 422
    approve.assert_not_called()

    response = _post(rf, API + "/approvals", {**H2_COMMAND, "actor": "external", "role": "sre"})
    assert response.status_code == 202
    approve.assert_called_once_with(INCIDENT_ID, actor="named-operator", role="platform",
                                    idempotency_key="h2-key", rationale="", **BINDING)


def test_h3_offers_close_only_after_the_current_verdict_is_acknowledged(rf, monkeypatch):
    digest = "d" * 64
    payment_sample = {"scope": "payments-api", "eligible": 6087, "failed": 2, "overflow": 0}
    verification = {"status": "verified", "digest": digest, "consecutive_healthy": 5, "required": 5,
                    "proof": [payment_sample], "samples": [{**payment_sample, "eligible": 8254}]}
    acknowledgment = {"actor": "original-sre", "verification_digest": "superseded"}
    projection = _projection("AWAITING_H3", {"verification": verification, "acknowledgment": acknowledgment})
    monkeypatch.setattr(handoff.handoff, "detail", lambda *args, **kwargs: dict(projection))

    stale = _view(rf.get(PAGE), "sre").content.decode()
    assert "6087" in stale and f'action="{PAGE}/verification"' in stale
    assert "Controlled synthetic payment probes used for verification" in stale
    assert ">8254</td>" not in stale
    assert f'name="verification_digest" value="{digest}"' in stale

    acknowledgment["verification_digest"] = digest
    assert f'action="{PAGE}/closure"' in _view(rf.get(PAGE), "sre").content.decode()
    assert f'action="{PAGE}/closure"' not in _view(rf.get(PAGE), "platform").content.decode()
