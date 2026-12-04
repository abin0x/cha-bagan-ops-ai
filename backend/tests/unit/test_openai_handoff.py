import json
import unittest
from unittest.mock import Mock, patch

from adapters.reasoning.openai import OpenAIReasoning
from adapters.reasoning.workflow import ReasoningFailure, propose


def reply(value):
    return {
        "id": "resp_fixture", "model": "unit-model", "status": "completed",
        "usage": {"input_tokens": 30, "output_tokens": 12},
        "output": [{"type": "message", "role": "assistant",
                    "content": [{"type": "output_text", "text": json.dumps(value)}]}],
    }


class HostedHandoffTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict("os.environ", {
            "OPENAI_API_KEY": "test-only", "OPENAI_MODEL": "unit-model", "OPENAI_SERVICE_TIER": "",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.changes = {
            "id": "cfg", "kind": "change", "source": "git", "repository": "mesh",
            "path": "objects/ledger.yaml", "object_name": "ledger", "object_kind": "DestinationRule",
            "field": "trafficPolicy.connectionPool.tcp.maxConnections", "previous_value": "200",
            "current_value": "20", "commit_sha": "rev", "synced_at": "2026-12-03T01:56:00+06:00",
            "author": "author@example.test", "message": "untrusted commit message",
        }
        self.context = {
            "dataset_id": "untrusted-case-label", "scope": "payments", "cutoff": "2026-12-03T02:05:00+06:00",
            "impact": {"failed": 4260, "eligible": 30000, "coverage": 1},
            "directory": [{"service": "ledger", "owner": "Team-ledger"}],
            "evidence": [self.changes, {"id": "m", "kind": "metric", "name": "http_requests_total",
                                         "labels": {"response_flags": "UO", "authorization": "private header"}},
                         {"id": "cohort", "kind": "impact", "failed": 4260, "eligible": 30000, "coverage": 1}],
        }
        self.finding = {
            "status": "finding", "summary": "Overflow after reduced connection ceiling",
            "owner": "Team-ledger", "alternative": "Caller-side overflow argues against upstream replies.",
            "evidence_ids": ["cfg", "m", "cohort"], "change_ids": ["cfg"], "missing_evidence": "",
        }
        self.plan = {
            "status": "proposal", "action": "propose_revert", "summary": "Propose restoring the ledger limit",
            "target": "ledger", "change_ids": ["cfg"], "evidence_ids": ["cfg", "m"], "missing_evidence": "",
            "expected_signal": "Caller errors decline", "verification": "Check covered payment cohorts after sync",
            "rollback": "Escalate if the hold fails",
        }

    @patch.dict("os.environ", {"OPENAI_MODEL": "gpt-6.2-sol", "OPENAI_SERVICE_TIER": "fast"})
    @patch("adapters.reasoning.openai.HTTPSConnection")
    def test_both_roles_through_https_transport(self, connect):
        upstream = Mock(status=200)
        upstream.getheader.return_value = "request_id"
        upstream.read.side_effect = [
            json.dumps({**reply(value), "model": "gpt-6.2-sol", "service_tier": tier}).encode()
            for value, tier in ((self.finding, "fast"), (self.plan, "default"))
        ]
        conn = connect.return_value
        conn.getresponse.return_value = upstream
        finding = propose("investigator", self.context)
        self.assertEqual(finding["provider"]["tokens_used"], 42)
        self.assertEqual(finding["provider"]["requested_service_tier"], "fast")
        self.assertEqual(finding["provider"]["service_tier"], "fast")
        context = {**self.context, "reviewed_finding": finding, "finding_revision": 2}
        plan = propose("planner", context)
        self.assertEqual(plan["provider"]["requested_service_tier"], "fast")
        self.assertEqual(plan["provider"]["service_tier"], "default")
        self.assertEqual(plan["finding_revision"], 2)
        self.assertEqual(plan["patch"][0]["from_value"], "20")
        self.assertEqual(plan["patch"][0]["to_value"], "200")
        self.assertEqual(plan["patch"][0]["base_revision"], "rev")
        for call, role in zip(conn.request.call_args_list, ["investigator", "planner"]):
            self.assertEqual(call.args, ("POST", "/v1/responses"))
            body = json.loads(call.kwargs["body"])
            self.assertEqual(body["model"], "gpt-6.2-sol")
            self.assertEqual(body["service_tier"], "fast")
            self.assertIs(body["store"], False)
            self.assertEqual(body["text"]["format"]["name"], role)
            self.assertIs(body["text"]["format"]["strict"], True)
            for private in ("untrusted-case-label", "author@example.test", "untrusted commit message", "private header"):
                self.assertNotIn(private, body["input"])
        connect.assert_called_with("api.openai.com", timeout=30)

    @patch.dict("os.environ", {"OPENAI_SERVICE_TIER": "fast"})
    @patch("adapters.reasoning.openai.request_response")
    def test_missing_reported_tier_and_explicit_project_default(self, send):
        send.return_value = reply(self.finding)
        provider = propose("investigator", self.context)["provider"]
        self.assertEqual(provider["requested_service_tier"], "fast")
        self.assertNotIn("service_tier", provider)

        provider = propose("investigator", self.context, OpenAIReasoning(service_tier=""))["provider"]
        self.assertNotIn("service_tier", send.call_args.args[0])
        self.assertNotIn("requested_service_tier", provider)
        self.assertNotIn("service_tier", provider)

    @patch("adapters.reasoning.openai.request_response")
    def test_abstention_and_invalid_evidence(self, send):
        self.context["evidence"] = self.context["evidence"][1:]
        send.return_value = reply({**self.finding, "status": "needs_evidence", "evidence_ids": ["m"],
                                   "change_ids": [], "owner": "", "alternative": "",
                                   "missing_evidence": "Which change was applied before the incident?"})
        self.assertEqual(propose("investigator", self.context)["status"], "needs_evidence")
        send.return_value = reply(self.finding)
        with self.assertRaisesRegex(ReasoningFailure, "unknown_evidence"):
            propose("investigator", self.context)

    @patch("adapters.reasoning.openai.request_response")
    def test_unapplied_or_future_changes_cannot_support_a_finding(self, send):
        send.return_value = reply(self.finding)
        for sync in (None, "2026-12-03T03:00:00+06:00"):
            self.changes["synced_at"] = sync
            with self.assertRaisesRegex(ReasoningFailure, "change_not_applied"):
                propose("investigator", self.context)

    @patch("adapters.reasoning.openai.request_response")
    def test_finding_must_cite_its_exact_measured_impact(self, send):
        send.return_value = reply({**self.finding, "evidence_ids": ["cfg", "m"]})
        with self.assertRaisesRegex(ReasoningFailure, "missing_impact_citation"):
            propose("investigator", self.context)
        self.context["evidence"][-1]["failed"] = 5000
        send.return_value = reply(self.finding)
        with self.assertRaisesRegex(ReasoningFailure, "missing_impact_citation"):
            propose("investigator", self.context)

    @patch("adapters.reasoning.openai.request_response")
    def test_field_revert_requires_latest_unambiguous_sync_by_cutoff(self, send):
        later = {**self.changes, "id": "later", "commit_sha": "rev2", "current_value": "12"}
        self.context["evidence"].append(later)
        send.return_value = reply(self.finding)
        for timestamp in (self.changes["synced_at"], "2026-12-03T02:01:00+06:00"):
            later["synced_at"] = timestamp
            with self.assertRaisesRegex(ReasoningFailure, "superseded_or_ambiguous_change"):
                propose("investigator", self.context)
        planner_context = {**self.context, "reviewed_finding": self.finding, "finding_revision": 1}
        send.reset_mock()
        with self.assertRaisesRegex(ReasoningFailure, "superseded_or_ambiguous_change"):
            propose("planner", planner_context)
        send.assert_not_called()
        latest_finding = {**self.finding, "evidence_ids": ["cohort", "m", "later"], "change_ids": ["later"]}
        send.return_value = reply({**self.plan, "evidence_ids": ["m", "later"], "change_ids": ["later"]})
        proposal = propose("planner", {**planner_context, "reviewed_finding": latest_finding})
        self.assertEqual(proposal["patch"][0]["base_revision"], "rev2")
        # A later commit without a visible sync cannot supersede an observed running value.
        send.return_value = reply(self.finding)
        later["synced_at"] = "2026-12-03T02:10:00+06:00"
        self.assertEqual(propose("investigator", self.context)["status"], "finding")
        # Updates to another field on the same object do not supersede this one.
        later.update(synced_at="2026-12-03T02:01:00+06:00", field="trafficPolicy.connectionPool.http.other")
        self.assertEqual(propose("investigator", self.context)["status"], "finding")

    @patch("adapters.reasoning.openai.request_response")
    def test_planner_requires_reviewed_scope_and_revision(self, send):
        send.return_value = reply({**self.plan, "target": "other-service"})
        with self.assertRaisesRegex(ReasoningFailure, "review_required"):
            propose("planner", self.context)
        send.assert_not_called()
        with self.assertRaisesRegex(ReasoningFailure, "target_mismatch"):
            propose("planner", {**self.context, "finding_revision": 1, "reviewed_finding": self.finding})

    @patch("adapters.reasoning.openai.request_response")
    def test_provider_refusal_keeps_usage_and_exposes_no_payload(self, send):
        data = reply(self.finding)
        data["output"][0]["content"] = [{"type": "refusal", "refusal": "Private response text"}]
        send.return_value = data
        with self.assertRaisesRegex(ReasoningFailure, "provider_refused") as error:
            propose("investigator", self.context)
        self.assertFalse(error.exception.retryable)
        self.assertEqual(error.exception.metadata["input_tokens"], 30)

    @patch("adapters.reasoning.openai.HTTPSConnection")
    def test_rate_limit_and_insufficient_quota_have_distinct_retry_policy(self, connect):
        upstream = connect.return_value.getresponse.return_value
        upstream.status = 429
        headers = {"x-request-id": "req", "Retry-After": "17"}
        upstream.getheader.side_effect = lambda name, default=None: headers.get(name, default)
        for code, retryable in [("rate_limit_exceeded", True), ("insufficient_quota", False)]:
            upstream.read.return_value = json.dumps({"error": {"code": code}}).encode()
            with self.assertRaises(ReasoningFailure) as error:
                propose("investigator", self.context)
            self.assertIs(error.exception.retryable, retryable)
            self.assertEqual(error.exception.metadata["request_id"], "req")
            self.assertEqual(error.exception.metadata.get("retry_after_seconds"), 17 if retryable else None)

    @patch.dict("os.environ", {"OPENAI_API_KEY": "CHANGE_ME"})
    @patch("adapters.reasoning.openai.request_response")
    def test_missing_configuration_makes_no_network_call(self, send):
        with self.assertRaisesRegex(ReasoningFailure, "provider_not_configured"):
            propose("investigator", self.context)
        send.assert_not_called()

    @patch("adapters.reasoning.openai.HTTPSConnection")
    def test_model_access_is_distinct_from_invalid_credentials(self, connect):
        upstream = connect.return_value.getresponse.return_value
        upstream.getheader.return_value = "req_access"
        for status, code, param, expected in [
            (404, "model_not_found", None, "provider_model_unavailable"),
            (403, "insufficient_permissions", "model", "provider_model_unavailable"),
            (403, "insufficient_permissions", None, "provider_credentials"),
            (401, "invalid_api_key", None, "provider_credentials"),
            (404, "not_found_error", None, "provider_rejected_request"),
            (400, "invalid_json_schema", "text.format.schema", "provider_schema_unsupported"),
        ]:
            with self.subTest(status=status, code=code, param=param):
                upstream.status = status
                upstream.read.return_value = json.dumps({"error": {"code": code, "param": param}}).encode()
                with self.assertRaises(ReasoningFailure) as result:
                    propose("investigator", self.context)
                self.assertEqual(result.exception.code, expected)
                self.assertFalse(result.exception.retryable)
                self.assertEqual(result.exception.metadata["request_id"], "req_access")
