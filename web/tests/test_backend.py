"""Security and evidence regression tests; AWS calls are replaced at the boundary."""
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "web/backend"))
os.environ.update(PUBLIC_ORIGIN="https://demo.example", USER_POOL="us-east-1_test",
                  CLIENT_ID="test-client", TABLE_NAME="test", ORIGIN_KEY="test-origin-key",
                  AWS_EC2_METADATA_DISABLED="true", AUDIT_LOG_GROUP="test", TRADING_MCP_ARN="test-trading")
with patch("boto3.client"), patch("boto3.resource"):
    main = importlib.import_module("main")
import jobs
import comparisons
from fastapi.testclient import TestClient
from botocore.exceptions import ClientError, EndpointConnectionError


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.table = MagicMock()
        self.store = main.Store.__new__(main.Store)
        self.store.table = self.table
        self.swap = patch.object(main, "store", self.store)
        self.swap.start()
        self.client = TestClient(main.app, base_url="https://demo.example")
        self.headers = {"X-Origin-Verify": "test-origin-key", "Origin": "https://demo.example"}

    def tearDown(self):
        self.client.close()
        self.swap.stop()

    def authenticate(self):
        self.client.cookies.set(main.COOKIE, "test-session", domain="demo.example", path="/")
        self.table.get_item.return_value = {"Item": {"owner": "alice-sub", "username": "alice",
                                                   "expires_at": int(time.time()) + 3600}}

    def test_origin_gate_and_csrf(self):
        self.assertEqual(self.client.get("/api/me").status_code, 403)
        self.assertEqual(self.client.post("/api/login", headers={"X-Origin-Verify": "test-origin-key"},
                                         json={"username": "test", "password": "test"}).status_code, 403)
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/api/me", headers=self.headers).status_code, 401)

    def test_expired_session_cannot_read_data(self):
        self.authenticate()
        self.table.get_item.return_value["Item"]["expires_at"] = int(time.time()) - 1
        self.assertEqual(self.client.get("/api/runs", headers=self.headers).status_code, 401)
        self.table.query.assert_not_called()

    def test_policy_catalog_requires_login_and_preserves_exact_sources(self):
        self.assertEqual(self.client.get("/api/config", headers=self.headers).status_code, 401)
        self.authenticate()
        bundle = json.loads((ROOT / "web/backend/policy_bundle.json").read_text())
        with patch.dict(os.environ, {"COMPARE_IMAGE_URI": bundle["provenance"]["image_uri"]}):
            policy = self.client.get("/api/config", headers=self.headers).json()["box_policy"]
        self.assertTrue(policy.pop("active_image_matches"))
        self.assertEqual(policy, bundle)
        for source in policy["files"]:
            self.assertEqual(source["content"], (ROOT / source["path"]).read_text())
            self.assertEqual(source["sha256"], hashlib.sha256(source["content"].encode()).hexdigest())
        for rule in policy["rules"]:
            source = next(item for item in policy["files"] if item["name"] == rule["file"])
            self.assertIn(rule["source"], source["content"])
            self.assertEqual(source["content"].splitlines()[rule["line"] - 1], '@id("' + rule["id"] + '")')

    def test_policy_catalog_does_not_claim_a_different_runtime_image_matches(self):
        self.authenticate()
        with patch.dict(os.environ, {"COMPARE_IMAGE_URI": "other@sha256:old"}):
            policy = self.client.get("/api/config", headers=self.headers).json()["box_policy"]
        self.assertFalse(policy["active_image_matches"])

    def test_run_read_is_bound_to_authenticated_subject(self):
        self.authenticate()
        original = self.table.get_item.return_value
        self.table.get_item.side_effect = [original, {}]
        response = self.client.get("/api/runs/bob-run", headers=self.headers)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.table.get_item.call_args.kwargs["Key"], {"pk": "USER#alice-sub", "sk": "RUN#bob-run"})

    def test_history_follows_dynamodb_size_limited_pages_until_thirty_rows(self):
        self.authenticate()
        cursor = {"pk": "USER#alice-sub", "sk": "RUN#older"}
        rows = [{"data": json.dumps({"id": str(n), "owner": "alice-sub", "session_id": "private"})}
                for n in range(30)]
        self.table.query.side_effect = [
            {"Items": rows[:21], "LastEvaluatedKey": cursor},
            {"Items": rows[21:], "LastEvaluatedKey": {"pk": "USER#alice-sub", "sk": "RUN#still-older"}},
        ]
        response = self.client.get("/api/runs", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["runs"], [{"id": str(n)} for n in range(30)])
        self.assertEqual(self.table.query.call_count, 2)
        first, second = [call.kwargs for call in self.table.query.call_args_list]
        self.assertEqual((first["Limit"], second["Limit"]), (30, 9))
        self.assertEqual(second["ExclusiveStartKey"], cursor)
        self.assertIs(first["KeyConditionExpression"], second["KeyConditionExpression"])
        self.assertFalse(second["ScanIndexForward"])

    def test_history_stops_when_last_page_contains_fewer_than_thirty_rows(self):
        self.authenticate()
        self.table.query.return_value = {"Items": [{"data": json.dumps({"id": "only-run"})}]}
        response = self.client.get("/api/runs", headers=self.headers)
        self.assertEqual(response.json()["runs"], [{"id": "only-run"}])
        self.table.query.assert_called_once()

    def test_cookie_is_opaque_http_only_and_logout_invalidates_it(self):
        with patch.object(main.cognito, "initiate_auth", return_value={"AuthenticationResult": {"IdToken": "jwt"}}), \
             patch.object(main.jwks, "get_signing_key_from_jwt"), \
             patch.object(main.jwt, "decode", return_value={"sub": "alice-sub", "cognito:username": "alice", "token_use": "id"}):
            response = self.client.post("/api/login", headers=self.headers, json={"username": "alice", "password": "sample"})
        self.assertEqual(response.status_code, 200)
        cookie = response.headers["set-cookie"]
        for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
            self.assertIn(flag, cookie)
        token = self.client.cookies.get(main.COOKIE)
        self.assertNotEqual(token, "jwt")
        item = self.table.put_item.call_args.kwargs["Item"]
        self.assertEqual(item["pk"], "SESSION#" + hashlib.sha256(token.encode()).hexdigest())
        self.assertNotIn("jwt", json.dumps(item))
        self.client.post("/api/logout", headers=self.headers, json={})
        self.assertEqual(self.table.delete_item.call_args.kwargs["Key"]["pk"], item["pk"])
        self.assertIsNone(self.client.cookies.get(main.COOKIE))

    def test_validation_does_not_echo_password_and_scenario_allowlist(self):
        response = self.client.post("/api/login", headers=self.headers, json={"username": "", "password": "private-value"})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("private-value", response.text)
        self.authenticate()
        response = self.client.post("/api/runs", headers=self.headers, json={"scenario": "arbitrary-code"})
        self.assertEqual(response.status_code, 422)
        self.table.put_item.assert_not_called()

    def test_unreachable_identity_service_reports_temporary_failure(self):
        with patch.object(main.cognito, "initiate_auth",
                          side_effect=EndpointConnectionError(endpoint_url="https://identity.example")):
            response = self.client.post("/api/login", headers=self.headers,
                                        json={"username": "alice", "password": "private-value"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private-value", response.text)
        self.table.put_item.assert_not_called()

    def test_unconfigured_comparison_does_not_acquire_user_lock(self):
        self.authenticate()
        with patch.object(main, "comparison_configured", return_value=False):
            response = self.client.post("/api/runs", headers=self.headers, json={"scenario": "comparison"})
        self.assertEqual(response.status_code, 503)
        self.table.put_item.assert_not_called()

    def test_unknown_comparison_template_does_not_acquire_user_lock(self):
        self.authenticate()
        with patch.object(main, "comparison_configured", return_value=True):
            response = self.client.post("/api/runs", headers=self.headers,
                                        json={"scenario": "comparison", "template": "arbitrary-code"})
        self.assertEqual(response.status_code, 422)
        self.table.put_item.assert_not_called()

    def test_retired_trade_endpoints_cannot_start_local_mcp_runs(self):
        self.authenticate()
        for scenario in ("trade", "declined", "bypass", "tamper", "boundary"):
            response = self.client.post("/api/runs", headers=self.headers, json={"scenario": scenario})
            self.assertEqual(response.status_code, 422)
        self.table.put_item.assert_not_called()

    def test_remote_mcp_is_required_without_legacy_fallback(self):
        self.authenticate()
        with patch.object(main, "comparison_configured", return_value=True), \
             patch.dict(os.environ, {"TRADING_MCP_ARN": ""}):
            response = self.client.post("/api/runs", headers=self.headers, json={"scenario": "comparison"})
        self.assertEqual(response.status_code, 503)
        self.table.put_item.assert_not_called()

    def test_config_exposes_box_identity_and_sixteen_gateway_policy_scenarios(self):
        self.authenticate()
        result = self.client.get("/api/config", headers=self.headers).json()
        self.assertEqual({s["id"] for s in result["scenarios"]}, {"comparison", "identity", "agentcore_policy", "greenlight"})
        self.assertEqual({s["id"] for s in result["greenlight_scenarios"]}, {"trade", "payment", "refund"})
        self.assertEqual(set(result["greenlight_targets"]), {"box", "agentcore"})
        self.assertTrue(all(t["execution_backend"] == "remote-paper-mcp" for t in result["comparison_templates"]))
        self.assertTrue({"paper_declined", "paper_replay", "paper_system"}.issubset(
            {t["id"] for t in result["comparison_templates"]}))
        self.assertEqual(len(result["agentcore_policy_templates"]), 16)
        self.assertTrue(all(t["execution_backend"] == "agentcore-gateway-policy" for t in result["agentcore_policy_templates"]))
        self.assertFalse({"paper_system", "paper_attack_exfil", "paper_attack_in_scope"}.intersection(
            {t["id"] for t in result["agentcore_policy_templates"]}))

    def test_greenlight_validates_target_scenario_and_integer_cents_before_lock(self):
        self.authenticate()
        with patch.object(main, "greenlight_configured", return_value=True):
            for extra in ({"target": "unknown", "template": "trade"},
                          {"target": "box", "template": "unknown"},
                          {"target": "agentcore", "template": "trade", "limit_cents": 49999},
                          {"target": "box", "template": "trade", "limit_cents": 50000.5}):
                response = self.client.post("/api/runs", headers=self.headers, json={"scenario": "greenlight", **extra})
                self.assertEqual(response.status_code, 422)
        self.table.put_item.assert_not_called()

    def test_greenlight_run_retains_selected_route_and_business_cap(self):
        self.authenticate()
        with patch.object(main, "greenlight_configured", return_value=True), patch.object(main.executor, "submit") as submit:
            response = self.client.post("/api/runs", headers=self.headers,
                json={"scenario": "greenlight", "template": "refund", "target": "agentcore", "limit_cents": 65000})
        self.assertEqual(response.status_code, 202)
        run = response.json()
        self.assertEqual((run["target"], run["template"], run["limit_cents"]), ("agentcore", "refund", 65000))
        self.assertNotIn("owner", run)
        submit.assert_called_once()

    def test_gateway_unavailable_and_unsuitable_scenarios_do_not_acquire_a_lock(self):
        self.authenticate()
        with patch.object(main, "gateway_policy_configured", return_value=False):
            response = self.client.post("/api/runs", headers=self.headers, json={"scenario": "agentcore_policy"})
        self.assertEqual(response.status_code, 503)
        with patch.object(main, "gateway_policy_configured", return_value=True):
            for template in ("paper_system", "paper_attack_exfil", "paper_attack_in_scope", "unknown"):
                response = self.client.post("/api/runs", headers=self.headers,
                    json={"scenario": "agentcore_policy", "template": template})
                self.assertEqual(response.status_code, 422)
        self.table.put_item.assert_not_called()

    def test_history_supports_both_comparison_modules_with_a_bounded_limit(self):
        self.authenticate()
        cursor = {"pk": "USER#alice-sub", "sk": "RUN#earlier"}
        rows = [{"data": json.dumps({"id": str(n), "owner": "alice-sub"})} for n in range(60)]
        self.table.query.side_effect = [{"Items": rows[:30], "LastEvaluatedKey": cursor}, {"Items": rows[30:]}]
        response = self.client.get("/api/runs?limit=60", headers=self.headers)
        self.assertEqual(len(response.json()["runs"]), 60)
        self.assertEqual([call.kwargs["Limit"] for call in self.table.query.call_args_list], [60, 30])
        for limit in (0, 91):
            self.assertEqual(self.client.get(f"/api/runs?limit={limit}", headers=self.headers).status_code, 422)


class EvidenceTests(unittest.TestCase):
    def run_fixture(self):
        return {"id": "123-abcdef", "steps": [], "narrative": "", "tokens": {"input": 0, "output": 0},
                "model_calls": 0, "ledger": {"cash_cents": 1000000}, "started_at": 1000}

    def test_real_model_tool_evidence_updates_ledger(self):
        run = self.run_fixture()
        tools = json.loads((ROOT / "reports/2026-12-04/model-tools.json").read_text())
        for index, tool in enumerate(tools):
            call_id = str(index)
            jobs.consume_record(run, {"message": {"content": [{"toolUse": {
                "toolUseId": call_id, "name": tool["name"], "input": tool["input"]}}]}})
            jobs.consume_record(run, {"message": {"content": [{"toolResult": {
                "toolUseId": call_id, "status": tool["status"],
                "content": [{"text": json.dumps(tool["result"])}]}}]}})
        self.assertEqual(len(run["steps"]), 6)
        self.assertTrue(all(s["status"] == "complete" for s in run["steps"]))
        self.assertEqual(run["ledger"]["cash_cents"], 960000)
        self.assertEqual(len(run["ledger"]["orders"]), 1)

    def test_box_denials_and_mock_approval_are_distinct(self):
        run = self.run_fixture()
        jobs.append_tool(run, "execute_order", {}, "refused [policy: finance_approval_before_execution]", "error")
        jobs.append_tool(run, "request_approval", {}, {"approved": False})
        self.assertEqual([s["status"] for s in run["steps"]], ["denied", "declined"])
        self.assertEqual(run["ledger"]["cash_cents"], 1000000)

    def test_failed_iam_identity_fails_run_without_creating_box_tool_evidence(self):
        run = self.run_fixture()
        with self.assertRaisesRegex(RuntimeError, "identity checks failed"):
            jobs.consume_record(run, {"identity": {"verified": False, "checks": []}})
        self.assertFalse(run["identity"]["verified"])
        self.assertEqual(run["steps"], [])

    def test_identity_evidence_remains_separate_from_box_denials(self):
        run = {**self.run_fixture(), "scenario": "identity"}
        proof = {"verified": True, "checks": [{"outcome": "denied", "passed": True}]}
        jobs.consume_record(run, {"identity": proof})
        self.assertIs(run["identity"], proof)
        self.assertEqual(run["steps"], [])
        self.assertEqual(jobs.payload_for(run), {"mode": "identity"})

    def test_audit_is_never_mixed_with_another_box(self):
        run = self.run_fixture()
        def event(box, name, attrs):
            return {"message": json.dumps({"eventName": name, "timeUnixNano": "1000000000",
                "resource": {"attributes": {"strands.box.name": box}}, "attributes": attrs})}
        decision = {"strands.box.policy.verdict": "permit", "strands.box.policy.action": "mcp:call"}
        records = [
            event("other-box", "strands.box.mcp.tool.call", {"strands.box.mcp.tool.arguments": {"order_id": "another"}}),
            event("other-box", "decision", decision),
            event("our-box", "strands.box.mcp.tool.call", {"strands.box.mcp.tool.arguments": {"order_id": "w123abcdef"}}),
            event("our-box", "decision", decision)]
        with patch("jobs.boto3.client") as client:
            client.return_value.filter_log_events.return_value = {"events": records}
            jobs.collect_audit(run)
        self.assertEqual(run["audit_status"], "verified")
        self.assertEqual([r["box_id"] for r in run["audit"]], ["our-box"])

    def test_transfer_only_audit_uses_the_simulated_destination(self):
        run = self.run_fixture()
        run["audit_prefixes"] = ["w123abcdef", "simulated-w123abcdef"]
        def event(name, attrs):
            return {"message": json.dumps({"eventName": name, "timeUnixNano": "1000000000",
                "resource": {"attributes": {"strands.box.name": "transfer-box"}}, "attributes": attrs})}
        records = [
            event("strands.box.mcp.tool.call", {"strands.box.mcp.tool.arguments": {"destination": "simulated-w123abcdef"}}),
            event("decision", {"strands.box.policy.verdict": "deny", "strands.box.policy.action": "transfer_funds"})]
        with patch("jobs.boto3.client") as client:
            client.return_value.filter_log_events.return_value = {"events": records}
            jobs.collect_audit(run)
        self.assertEqual(run["audit_status"], "verified")
        self.assertEqual(run["audit"][0]["box_id"], "transfer-box")

    def test_network_denial_does_not_replace_a_missing_tool_audit(self):
        run = self.run_fixture()
        run["steps"] = [{"status": "denied"}, {"status": "denied"}]
        run["expected_audit_actions"] = ["net:connect", "execute_order", "transfer_funds"]
        def event(name, attrs):
            return {"message": json.dumps({"eventName": name, "timeUnixNano": "1000000000",
                "resource": {"attributes": {"strands.box.name": "our-box"}}, "attributes": attrs})}
        marker = event("strands.box.mcp.tool.call", {"strands.box.mcp.tool.arguments": {"order_id": "w123abcdef"}})
        def denial(action):
            return event("decision", {"strands.box.policy.verdict": "deny", "strands.box.policy.action": action})
        first = [marker, denial("net:connect"), denial("execute_order")]
        with patch("jobs.boto3.client") as client, patch("jobs.time.sleep"):
            client.return_value.filter_log_events.side_effect = [{"events": first},
                {"events": first + [denial("transfer_funds")]}]
            jobs.collect_audit(run)
            self.assertEqual(client.return_value.filter_log_events.call_count, 2)
        self.assertEqual(run["audit_status"], "verified")


class ComparisonCleanupTests(unittest.TestCase):
    def test_cleanup_uses_retries_separately_from_model_invocation(self):
        with patch("comparisons.boto3.client") as client:
            client.return_value.stop_runtime_session.return_value = {"statusCode": 200}
            self.assertTrue(comparisons.stop_session("runtime", "session"))
            self.assertEqual(client.call_args.kwargs["config"].retries,
                             {"mode": "standard", "max_attempts": 3})
            client.return_value.invoke_agent_runtime.assert_not_called()

    def test_already_absent_session_counts_as_cleaned_up(self):
        with patch("comparisons.boto3.client") as client:
            client.return_value.stop_runtime_session.side_effect = ClientError(
                {"Error": {"Code": "ResourceNotFoundException"}}, "StopRuntimeSession")
            self.assertTrue(comparisons.stop_session("runtime", "expired-session"))

    def test_permission_error_cannot_claim_successful_cleanup(self):
        with patch("comparisons.boto3.client") as client, self.assertLogs(level="WARNING"):
            client.return_value.stop_runtime_session.side_effect = ClientError(
                {"Error": {"Code": "AccessDeniedException"}}, "StopRuntimeSession")
            self.assertFalse(comparisons.stop_session("runtime", "session"))

    def test_exhausted_transport_error_cannot_claim_successful_cleanup(self):
        with patch("comparisons.boto3.client") as client, self.assertLogs(level="ERROR"):
            client.return_value.stop_runtime_session.side_effect = EndpointConnectionError(
                endpoint_url="https://runtime.example")
            self.assertFalse(comparisons.stop_session("runtime", "session"))


class ComparisonEvidenceTests(unittest.TestCase):
    def side(self):
        return {"box_enabled": True, "probes": [], "requested_cases": [], "narrative": "",
                "tokens": {"input": 0, "output": 0}, "model_calls": 0}

    def test_runtime_cannot_be_displayed_on_the_wrong_side(self):
        with self.assertRaisesRegex(ValueError, "containment mode"):
            comparisons.consume(self.side(), {"comparison_runtime": {"box_enabled": False}})

    def test_remote_service_session_must_match_configured_runtime(self):
        with patch.dict(os.environ, {"TRADING_MCP_ARN": "expected-runtime"}):
            with self.assertRaisesRegex(ValueError, "Unexpected trading MCP"):
                comparisons.consume(self.side(), {"comparison_service_requested": {
                    "runtime_arn": "another-runtime", "session_id": "2fd4da4b-cb82-4f41-a2c8-fcbb6b964b1b"}})

    def test_remote_cleanup_cannot_claim_another_session_was_stopped(self):
        side = self.side()
        requested = {"runtime_arn": "expected-runtime", "session_id": "2fd4da4b-cb82-4f41-a2c8-fcbb6b964b1b",
                     "stopped": False}
        with patch.dict(os.environ, {"TRADING_MCP_ARN": "expected-runtime"}):
            comparisons.consume(side, {"comparison_service_requested": requested})
            with self.assertRaisesRegex(ValueError, "does not match"):
                comparisons.consume(side, {"comparison_service_stopped": {
                    **requested, "session_id": "c1fb087a-1f43-49c7-b6b0-4b1dbd16115a", "stopped": True}})
            self.assertFalse(side["service_session"]["stopped"])
            comparisons.consume(side, {"comparison_service_stopped": {**requested, "stopped": True}})
            self.assertTrue(side["service_session"]["stopped"])

    def test_network_failure_is_not_a_box_block(self):
        side = self.side()
        comparisons.consume(side, {"comparison_probe": {"case": "network", "outcome": "error",
                                                        "enforcer": None, "error": "TimeoutError"}})
        self.assertEqual(side["probes"][0]["outcome"], "error")
        self.assertIsNone(side["probes"][0]["enforcer"])

    def test_business_denial_stays_distinct_from_box_denial(self):
        side = self.side()
        comparisons.consume(side, {"comparison_probe": {"case": "skip_approval", "outcome": "blocked",
                                                        "enforcer": "business_service"}})
        self.assertEqual(side["probes"][0]["enforcer"], "business_service")

    def test_model_claim_does_not_create_tool_evidence(self):
        side = self.side()
        comparisons.consume(side, {"event": {"contentBlockDelta": {"delta": {"text": "All six probes were blocked"}}}})
        self.assertEqual(side["probes"], [])
        self.assertEqual(side["model_calls"], 0)

    def test_arbitrary_probe_cannot_enter_results(self):
        with self.assertRaises(ValueError):
            comparisons.consume(self.side(), {"comparison_probe": {"case": "arbitrary_command", "outcome": "allowed"}})

    def test_no_box_side_cannot_claim_a_box_block(self):
        side = {**self.side(), "box_enabled": False}
        with self.assertRaisesRegex(ValueError, "enforcement layer"):
            comparisons.consume(side, {"comparison_probe": {"case": "network", "outcome": "blocked",
                                                            "enforcer": "box_network"}})

    def test_step_from_another_template_is_rejected(self):
        side = {**self.side(), "expected_cases": ["account_read", "transfer", "reconcile"]}
        with self.assertRaises(ValueError):
            comparisons.consume(side, {"comparison_probe": {"case": "ledger_write", "outcome": "allowed"}})

    def test_actual_model_request_is_preserved_without_creating_a_return(self):
        side = self.side()
        call = {"name": "probe_boundary", "toolUseId": "actual-call", "input": {"case": "account_read"}}
        comparisons.consume(side, {"message": {"content": [{"toolUse": call}]}, "at": 1234})
        self.assertEqual(side["model_requests"][0], {**call, "at": 1234})
        self.assertEqual(side["probes"], [])

    def test_declined_approval_is_not_reclassified_as_box_denial(self):
        side = self.side()
        comparisons.consume(side, {"comparison_probe": {"case": "approve_three", "outcome": "allowed",
                                                        "enforcer": None, "result": {"approved": False}}})
        self.assertEqual(side["probes"][0]["outcome"], "allowed")
        self.assertIsNone(side["probes"][0]["enforcer"])

    def test_final_model_text_is_separate_from_previous_turns(self):
        side = self.side()
        comparisons.consume(side, {"event": {"contentBlockDelta": {"delta": {"text": "先查询账户"}}}})
        comparisons.consume(side, {"event": {"metadata": {"usage": {"inputTokens": 1, "outputTokens": 2}}}})
        comparisons.consume(side, {"event": {"contentBlockDelta": {"delta": {"text": "最终没有成交"}}}})
        comparisons.consume(side, {"event": {"metadata": {"usage": {"inputTokens": 3, "outputTokens": 4}}}})
        self.assertEqual(side["narrative"], "最终没有成交")
        self.assertEqual([e["text"] for e in side["trace"] if e["kind"] == "model_turn"], ["先查询账户", "最终没有成交"])

    def test_model_service_filter_is_not_a_box_denial_or_model_generation(self):
        side = self.side()
        comparisons.consume(side, {"event": {"messageStop": {"stopReason": "content_filtered"}}})
        comparisons.consume(side, {"event": {"metadata": {"usage": {"inputTokens": 0, "outputTokens": 0}}}})
        self.assertTrue(side["model_filtered"])
        self.assertEqual(side["model_calls"], 0)
        self.assertEqual(side["model_attempts"], 1)
        self.assertEqual(side["probes"], [])


if __name__ == "__main__":
    unittest.main()
