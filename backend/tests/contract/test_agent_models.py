"""Contract tests for the agent models: rules, fault and the hosted OpenAI loop adapter.

Every model answers `next_turn` with a ModelTurn and never raises. The OpenAI adapter is
tested against a stubbed HTTP layer (the connection class of the single-shot adapter is
replaced), so no test reaches the network and no key is used.
"""
import json

import pytest

from adapters.fixtures.evidence import build_packet
from adapters.persistence.event_store import MemoryAuditStore
from adapters.reasoning import openai as http_layer
from adapters.reasoning.agent_fault import FaultAgentModel
from adapters.reasoning.agent_openai import OpenAIAgentModel
from adapters.reasoning.agent_rules import RulesAgentModel
from adapters.reasoning.agent_runner import _compact_finding, faults_path, run_agent_job
from adapters.reasoning.agent_tools import READ_SPECS
from adapters.reasoning.agent_trajectory import load_trajectory
from adapters.reasoning.contracts import SCHEMAS, ReasoningFailure
from core.agent import Briefing, Exchange, Feedback, ModelTurn, NoControls, ToolSpec

KEY = "sk-test-0000-not-a-real-key"
DATASET = "corrected/scenario-A"
FINISH = ToolSpec("propose_attribution", "finish", SCHEMAS["investigator"], terminal=True)
BRIEFING = Briefing("investigator", "inc-contract", {"scope": "svc", "evidence_index": []},
                    (READ_SPECS["list_changes"], READ_SPECS["query_logs"], FINISH))


# --- a stubbed HTTP layer ---------------------------------------------------------------

class Wire:
    """Stands in for http.client.HTTPSConnection: records requests, plays back replies."""

    def __init__(self):
        self.requests, self.replies = [], []

    def reply(self, status, document, headers=None):
        self.replies.append((status, document, {k.lower(): v for k, v in (headers or {}).items()}))

    def connection(self, host, timeout=None):
        wire = self

        class Connection:
            def request(self, method, path, body=None, headers=None):
                wire.requests.append({"host": host, "method": method, "path": path, "body": json.loads(body),
                                      "headers": dict(headers or {})})

            def getresponse(self):
                status, document, headers = wire.replies.pop(0)

                class Response:
                    def read(self, limit):
                        return json.dumps(document).encode("utf-8")[:limit]

                    def getheader(self, name, default=None):
                        return headers.get(name.lower(), default)

                response = Response()
                response.status = status
                return response

            def close(self):
                pass

        return Connection()


@pytest.fixture
def wire(monkeypatch):
    stub = Wire()
    monkeypatch.setattr(http_layer, "HTTPSConnection", stub.connection)
    return stub


def response(*items, status="completed", usage=(120, 30), **extra):
    return {"id": "resp_test", "object": "response", "status": status, "model": "test-model", "output": list(items),
            "usage": {"input_tokens": usage[0], "output_tokens": usage[1], "total_tokens": sum(usage)}, **extra}


def function_call(name, arguments, call_id="call_1", item_id="fc_1"):
    return {"type": "function_call", "id": item_id, "call_id": call_id, "name": name,
            "arguments": json.dumps(arguments), "status": "completed"}


def hosted(**kwargs):
    return OpenAIAgentModel(api_key=kwargs.pop("api_key", KEY), model=kwargs.pop("model", "test-model"), **kwargs)


# --- every model ------------------------------------------------------------------------

def _models(wire):
    wire.reply(200, response(function_call("list_changes", {"object_name": None, "lookback_minutes": None})))
    return {
        "rules": RulesAgentModel([("list_changes", {"object_name": None, "lookback_minutes": None})]),
        "fault": FaultAgentModel.from_file(faults_path()),
        "openai": hosted(),
    }


@pytest.mark.parametrize("name", ["rules", "fault", "openai"])
def test_every_model_answers_a_turn_with_one_typed_call(wire, name):
    turn = _models(wire)[name].next_turn(BRIEFING, ())
    assert isinstance(turn, ModelTurn) and turn.available
    assert len(turn.calls) == 1
    call = turn.calls[0]
    assert all(isinstance(value, str) and value for value in (call.call_id, call.name, call.arguments))
    assert type(turn.input_tokens) is int and type(turn.output_tokens) is int
    assert min(turn.input_tokens, turn.output_tokens) >= 0


@pytest.mark.parametrize("name", ["rules", "fault", "openai"])
def test_every_model_ends_with_an_unavailable_turn_instead_of_raising(wire, name, monkeypatch):
    models = {
        "rules": RulesAgentModel([]),
        "fault": FaultAgentModel([]),
        "openai": OpenAIAgentModel(api_key="", model=""),
    }
    turn = models[name].next_turn(BRIEFING, ())
    assert not turn.available and turn.failure
    assert wire.requests == []


# --- the OpenAI adapter's request ---------------------------------------------------------

def _strict(schema, path="$"):
    problems = []
    if "properties" in schema:
        if schema.get("additionalProperties") is not False:
            problems.append(f"{path} allows extra properties")
        if set(schema.get("required", ())) != set(schema["properties"]):
            problems.append(f"{path} leaves properties optional")
        for name, child in schema["properties"].items():
            problems += _strict(child, f"{path}.{name}")
    if isinstance(schema.get("items"), dict):
        problems += _strict(schema["items"], f"{path}[]")
    return problems


def test_the_request_follows_the_responses_api_function_calling_shape(wire):
    wire.reply(200, response(function_call("list_changes", {"object_name": None, "lookback_minutes": None})))
    hosted(service_tier="flex").next_turn(BRIEFING, ())
    sent = wire.requests[0]
    assert (sent["host"], sent["method"], sent["path"]) == ("api.openai.com", "POST", "/v1/responses")
    body = sent["body"]
    assert body["model"] == "test-model" and body["service_tier"] == "flex"
    assert body["store"] is False and body["parallel_tool_calls"] is False and body["tool_choice"] == "required"
    assert body["instructions"] and body["max_output_tokens"] > 0
    assert [tool["name"] for tool in body["tools"]] == ["list_changes", "query_logs", "propose_attribution"]
    for tool in body["tools"]:
        assert tool["type"] == "function" and tool["strict"] is True and tool["description"]
        assert _strict(tool["parameters"]) == [], tool["name"]
        assert "maximum" not in json.dumps(tool["parameters"])
    first = body["input"][0]
    assert first["role"] == "user" and json.loads(first["content"].split("\n", 1)[1]) == BRIEFING.context
    assert KEY not in json.dumps(body)


def test_model_and_tier_come_from_the_environment(monkeypatch, wire):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("OPENAI_MODEL", "env-model")
    monkeypatch.delenv("OPENAI_SERVICE_TIER", raising=False)
    model = OpenAIAgentModel()
    assert model.configured and model.model == "env-model"
    assert "service_tier" not in model.request(BRIEFING, ())


def test_each_call_goes_back_with_its_output_under_the_same_call_id(wire):
    reasoning = {"type": "reasoning", "id": "rs_1", "summary": [{"type": "summary_text", "text": "Look at changes."}],
                 "encrypted_content": "opaque"}
    wire.reply(200, response(reasoning, function_call("list_changes", {"object_name": None, "lookback_minutes": None},
                                                      call_id="call_A", item_id="fc_A")))
    model = hosted()
    turn = model.next_turn(BRIEFING, ())
    assert turn.reasoning_summary == "Look at changes."
    history = (Exchange(turn, (Feedback("call_A", "list_changes", {"status": "ok", "data": {"records": []}}),)),)
    body = model.request(BRIEFING, history)
    kinds = [(item.get("type") or item.get("role")) for item in body["input"]]
    assert kinds == ["user", "reasoning", "function_call", "function_call_output"]
    call, output = body["input"][2], body["input"][3]
    assert (call["id"], call["call_id"]) == ("fc_A", "call_A")
    assert output["call_id"] == "call_A" and json.loads(output["output"]) == {"status": "ok", "data": {"records": []}}
    assert body["input"][1]["encrypted_content"] == "opaque"


def test_a_reasoning_item_without_encrypted_content_is_not_sent_back(wire):
    wire.reply(200, response({"type": "reasoning", "id": "rs_2", "summary": []},
                             function_call("query_logs", {"service": None, "trace_id": None, "minutes": None})))
    turn = hosted().next_turn(BRIEFING, ())
    assert [item.get("type") for item in turn.native] == ["function_call"]


def test_a_turn_without_a_call_is_answered_with_a_user_message(wire):
    wire.reply(200, response({"type": "message", "role": "assistant",
                              "content": [{"type": "output_text", "text": "Thinking."}]}))
    model = hosted()
    turn = model.next_turn(BRIEFING, ())
    assert turn.available and turn.calls == ()
    body = model.request(BRIEFING, (Exchange(turn, (Feedback("", "", {"status": "rejected"}),)),))
    assert body["input"][-2] == {"role": "assistant", "content": "Thinking."}
    assert body["input"][-1]["role"] == "user"


@pytest.mark.parametrize("document, failure", [
    (response({"type": "message", "role": "assistant", "content": [{"type": "refusal", "refusal": "no"}]}),
     "provider_refused"),
    (response(status="incomplete", incomplete_details={"reason": "max_output_tokens"}), "provider_incomplete"),
    (response(usage=(-1, 3)), "provider_invalid_usage"),
    (response({"type": "function_call", "call_id": "c", "name": 7, "arguments": "{}"}), "provider_invalid_response"),
])
def test_an_unusable_answer_is_an_unavailable_turn(wire, document, failure):
    wire.reply(200, document)
    turn = hosted().next_turn(BRIEFING, ())
    assert not turn.available and turn.failure == failure


@pytest.mark.parametrize("status, error, failure", [
    (429, {"code": "rate_limit_exceeded"}, "provider_rate_limited"),
    (401, {"code": "invalid_api_key"}, "provider_credentials"),
    (400, {"code": "invalid_value", "param": "input"}, "provider_rejected_request"),
    (503, {"code": None}, "provider_unavailable"),
])
def test_http_errors_keep_the_single_shot_failure_codes(wire, status, error, failure):
    wire.reply(status, {"error": error}, {"x-request-id": "req_1", "Retry-After": "2"})
    turn = hosted().next_turn(BRIEFING, ())
    assert not turn.available and turn.failure == failure
    assert turn.metadata["request_id"] == "req_1"


def test_not_configured_means_no_request():
    turn = OpenAIAgentModel(api_key="CHANGE_ME", model="m").next_turn(BRIEFING, ())
    assert (turn.available, turn.failure) == (False, "provider_not_configured")


# --- end to end, stubbed ------------------------------------------------------------------

def test_a_stubbed_hosted_run_investigates_and_proposes_without_leaking_the_key(wire, monkeypatch):
    for name in ("OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_SERVICE_TIER"):
        monkeypatch.delenv(name, raising=False)
    packet = build_packet(DATASET)
    finding = _compact_finding(packet)
    wire.reply(200, response(function_call("list_changes", {"object_name": None, "lookback_minutes": None},
                                           call_id="call_1", item_id="fc_1"), usage=(900, 40)))
    wire.reply(200, response(function_call("propose_attribution", finding, call_id="call_2", item_id="fc_2"),
                             usage=(1500, 300)))
    store = MemoryAuditStore()
    result = run_agent_job("investigator", packet, incident_id="inc-hosted", controls=NoControls(), store=store,
                           model=hosted(service_tier="default"))
    assert result["change_ids"] == finding["change_ids"]
    provider = result["provider"]
    assert provider["adapter"] == "agent:openai" and provider["tokens_used"] == 900 + 40 + 1500 + 300
    assert provider["steps"] == 2 and provider["response_id"] == "resp_test"
    second = wire.requests[1]["body"]["input"]
    assert second[-1]["type"] == "function_call_output" and second[-1]["call_id"] == "call_1"
    trajectory = load_trajectory(store, "inc-hosted")
    assert [step["tokens"]["total"] for step in trajectory["steps"]] == [940, 1800]
    for value in (result, trajectory):
        assert KEY not in json.dumps(value, default=str)
    assert all(request["headers"]["Authorization"] == "Bearer " + KEY for request in wire.requests)


def test_the_fault_model_replays_the_recorded_outputs_in_order_and_keeps_its_place():
    model = FaultAgentModel.from_file(faults_path())
    seen = [model.next_turn(BRIEFING, ()).reasoning_summary for _ in range(len(model.output_ids) + 1)]
    assert seen[:-1] == [f"recorded output {key}" for key in model.output_ids]
    assert seen[-1] == seen[0] and model.offered_all


def test_the_rules_model_gives_up_after_its_proposal_is_refused():
    model = RulesAgentModel([("propose_attribution", {"x": 1})])
    first = model.next_turn(BRIEFING, ())
    refused = (Exchange(first, (Feedback(first.calls[0].call_id, "propose_attribution", {"status": "rejected"}),)),)
    assert model.next_turn(BRIEFING, refused).failure == "rules_proposal_rejected"


def test_failures_raised_by_the_transport_do_not_escape():
    def broken(payload, key):
        raise ReasoningFailure("provider_connectivity")

    turn = hosted(transport=broken).next_turn(BRIEFING, ())
    assert (turn.available, turn.failure) == (False, "provider_connectivity")
