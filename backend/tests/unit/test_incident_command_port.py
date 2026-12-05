"""The command use cases sit behind the IncidentCommand port, and the routes call the port."""
import inspect
import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from django.urls import resolve

from adapters.persistence import commands as adapter
from adapters.persistence.commands import DjangoIncidentCommand
from core.ports import IncidentCommand
from entrypoints.api import handoff as views

INCIDENT_ID = UUID("a14ccd99-426d-4a3b-801e-0613275e62d4")
DIGEST = "d" * 64
COMMANDS = ["start_investigation", "confirm_attribution", "edit_plan", "execute_action", "decide_approval",
            "record_verification", "close_incident", "request_route_action"]
ROUTE = "route/some-service /some/path"
EDIT = {"plan_revision": 2, "plan_digest": DIGEST, "values": {"spec.limit": "150"}, "rationale": "keep headroom"}
H2 = {"decision": "approve", "stage": "merge", "pr_id": "recovery-change", "repository": "controlled-git/payments",
      "target": "ledger-service", "plan_revision": 2, "base_sha": "a" * 40, "head_sha": "b" * 40, "diff_digest": DIGEST}
ROUTES = [
    ("", {"dataset_id": "some/dataset"}, "sre", "start_investigation",
     ("some/dataset", "named-operator", {"as_of": None, "idempotency_key": "key-1", "reuse_prior_review": True})),
    (f"/{INCIDENT_ID}/attribution", {"decision": "confirm", "finding_revision": 3, "evidence_digest": DIGEST}, "sre",
     "confirm_attribution", (INCIDENT_ID, "named-operator", {
         "role": "sre", "services": [], "decision": "confirm", "finding_revision": 3, "evidence_digest": DIGEST,
         "idempotency_key": "key-1", "rationale": "", "correction": None})),
    (f"/{INCIDENT_ID}/plan-edits", EDIT, "sre", "edit_plan",
     (INCIDENT_ID, "named-operator", {"role": "sre", "idempotency_key": "key-1", **EDIT})),
    (f"/{INCIDENT_ID}/actions", {"plan_revision": 2, "plan_digest": DIGEST}, "platform", "execute_action",
     (INCIDENT_ID, "named-operator", {"role": "platform", "idempotency_key": "key-1", "plan_revision": 2,
                                      "plan_digest": DIGEST})),
    (f"/{INCIDENT_ID}/approvals", H2, "platform", "decide_approval",
     (INCIDENT_ID, "named-operator", {"role": "platform", "idempotency_key": "key-1", "rationale": "",
                                      **{k: v for k, v in H2.items() if k not in ("decision", "stage")}})),
    (f"/{INCIDENT_ID}/verification", {"verification_digest": DIGEST}, "sre", "record_verification",
     (INCIDENT_ID, "named-operator", {"role": "sre", "idempotency_key": "key-1", "verification_digest": DIGEST,
                                      "rationale": ""})),
    (f"/{INCIDENT_ID}/closure", {"verification_digest": DIGEST, "rationale": "held"}, "sre", "close_incident",
     (INCIDENT_ID, "named-operator", {"role": "sre", "idempotency_key": "key-1", "verification_digest": DIGEST,
                                      "rationale": "held"})),
    (f"/{INCIDENT_ID}/route-actions", {"route": ROUTE, "dry_run": False}, "platform", "request_route_action",
     (INCIDENT_ID, "named-operator", {"role": "platform", "idempotency_key": "key-1", "route": ROUTE,
                                      "dry_run": False, "approve": False})),
    (f"/{INCIDENT_ID}/route-actions", {"route": ROUTE, "dry_run": False, "approve": True, "plan_key": "plan-1",
                                       "acknowledged_holds": ["self_heal"]}, "sre", "request_route_action",
     (INCIDENT_ID, "named-operator", {"role": "sre", "idempotency_key": "key-1", "route": ROUTE, "dry_run": False,
                                      "approve": True, "plan_key": "plan-1", "acknowledged_holds": ["self_heal"]})),
]


def port_methods():
    return {name: member for name, member in vars(IncidentCommand).items()
            if inspect.isfunction(member) and not name.startswith("_")}


def test_the_port_names_the_commands_the_flow_has_and_its_history():
    assert sorted(port_methods()) == sorted([*COMMANDS, "history"])


def test_the_adapter_implements_every_method_of_the_port_with_the_same_parameters():
    for name, declared in port_methods().items():
        implemented = getattr(DjangoIncidentCommand, name)
        assert list(inspect.signature(implemented).parameters) == list(inspect.signature(declared).parameters), name


@pytest.mark.parametrize("name,use_case", [
    ("start_investigation", ("handoff", "start")), ("confirm_attribution", ("handoff", "review")),
    ("edit_plan", ("recovery", "edit_plan")), ("execute_action", ("recovery", "release")), ("decide_approval", ("recovery", "approve_merge")),
    ("record_verification", ("recovery", "acknowledge")), ("close_incident", ("recovery", "close")),
    ("request_route_action", ("guarded", "request_route_action")),
])
def test_each_command_is_one_call_to_the_use_case_that_already_exists(name, use_case, monkeypatch):
    module, function = use_case
    called = Mock(return_value={"id": "x"})
    monkeypatch.setattr(getattr(adapter, module), function, called)
    result = getattr(DjangoIncidentCommand(), name)("subject", "named-operator", {"role": "sre", "idempotency_key": "k"})
    assert result == {"id": "x"}
    called.assert_called_once_with("subject", actor="named-operator", role="sre", idempotency_key="k")


@pytest.mark.parametrize("suffix,body,group,name,expected", ROUTES, ids=[route[3] for route in ROUTES])
def test_each_command_route_calls_the_port(rf, monkeypatch, suffix, body, group, name, expected):
    port = Mock()
    getattr(port, name).return_value = {"id": str(INCIDENT_ID), "receipt": {"replayed": False}}
    monkeypatch.setattr(views, "commands", port)
    request = rf.post("/incidents" + suffix, json.dumps(body), content_type="application/json",
                      HTTP_IDEMPOTENCY_KEY="key-1")
    request.user = SimpleNamespace(
        is_authenticated=True, get_username=lambda: "named-operator",
        groups=SimpleNamespace(values_list=lambda *args, **kwargs: [group]),
    )
    route = resolve(request.path)
    response = route.func(request, **route.kwargs)
    assert response.status_code == 202, response.content
    getattr(port, name).assert_called_once_with(*expected)
    assert [call[0] for call in port.method_calls] == [name], "one command, nothing else"
