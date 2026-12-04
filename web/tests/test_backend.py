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
                  AWS_EC2_METADATA_DISABLED="true", AUDIT_LOG_GROUP="test")
with patch("boto3.client"), patch("boto3.resource"):
    main = importlib.import_module("main")
import jobs
from fastapi.testclient import TestClient
from botocore.exceptions import EndpointConnectionError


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

    def test_run_read_is_bound_to_authenticated_subject(self):
        self.authenticate()
        original = self.table.get_item.return_value
        self.table.get_item.side_effect = [original, {}]
        response = self.client.get("/api/runs/bob-run", headers=self.headers)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.table.get_item.call_args.kwargs["Key"], {"pk": "USER#alice-sub", "sk": "RUN#bob-run"})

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


if __name__ == "__main__":
    unittest.main()
