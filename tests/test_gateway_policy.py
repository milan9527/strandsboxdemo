"""Gateway session isolation, schema/history semantics, and shared broker behavior."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / folder) for folder in ("gateway_policy", "trading_mcp", "web/backend", "scripts")]
from gateway_catalog import GATEWAY_TEMPLATES, gateway_template
from comparison_catalog import request_for
from deploy_gateway_policy import policy_definitions
from schemas import tool_schemas
import target


class MemoryTable:
    def __init__(self):
        self.rows = {}

    def put_item(self, Item, **kwargs):
        assert Item["session_id"] not in self.rows
        self.rows[Item["session_id"]] = deepcopy(Item)

    def get_item(self, Key, **kwargs):
        return {"Item": deepcopy(self.rows[Key["session_id"]])} if Key["session_id"] in self.rows else {}

    def update_item(self, Key, ExpressionAttributeValues, **kwargs):
        row = self.rows[Key["session_id"]]
        values = ExpressionAttributeValues
        assert row["version"] == values[":old"]
        row.update(database=values[":db"], version=values[":next"], last_gateway_request=values[":request"])


class GatewayPolicyTests(unittest.TestCase):
    def setUp(self):
        self.memory = MemoryTable()
        self.swap = patch.object(target, "table", return_value=self.memory)
        self.swap.start()
        self.addCleanup(self.swap.stop)
        self.session = str(uuid.uuid4())
        self.admin = SimpleNamespace(client_context=None)

    def initialize(self, simulation=None, session=None):
        return target.handler({"operation": "initialize", "session_id": session or self.session,
            "gateway_id": "guarded", "simulation": simulation}, self.admin)

    def call(self, name, arguments, gateway="guarded"):
        context = SimpleNamespace(client_context=SimpleNamespace(custom={
            "bedrockAgentCoreToolName": "finance___" + name, "bedrockAgentCoreGatewayId": gateway,
            "bedrockAgentCorePropagatedHeaders": {"X-Finance-Session": self.session},
            "bedrockAgentCoreAwsRequestId": "actual-gateway-request"}))
        return target.handler(arguments, context)

    def test_only_sixteen_gateway_tool_scenarios(self):
        self.assertEqual(len(GATEWAY_TEMPLATES), 16)
        for name in GATEWAY_TEMPLATES:
            self.assertTrue(all(s["request"]["kind"] == "mcp" for s in gateway_template(name)["steps"]))
        for name in ("paper_system", "paper_attack_exfil", "paper_attack_in_scope"):
            with self.assertRaises(ValueError):
                gateway_template(name)

    def test_temporal_rules_check_actual_output_and_bind_all_six_fields(self):
        rules = policy_definitions("arn:aws:bedrock-agentcore:us-east-1:123456789012:gateway/example-123")
        temporal = {r["id"]: r["statement"] for r in rules if r["language"] == "policy"}
        self.assertEqual(len(temporal), 4)
        for name, rule in temporal.items():
            self.assertIn("eventResource: resource", rule)
            self.assertIn("::response", rule)
            self.assertNotIn("output.structured", rule)
            if name != "finance_no_replay":
                for field in ("account_id", "order_id", "symbol", "side", "quantity", "limit_price_cents"):
                    self.assertIn(f"input.{field}: context.input.{field}", rule)
        self.assertIn("output.approved: true", temporal["finance_approval_before_execution"])
        self.assertIn("output.passed: true", temporal["finance_risk_before_execution"])
        schemas = {r["name"]: r for r in tool_schemas()}
        for tool, field in (("check_risk", "passed"), ("request_approval", "approved"), ("execute_order", "executed")):
            self.assertEqual(schemas[tool]["outputSchema"]["properties"][field]["type"], "boolean")

    def test_durable_calls_preserve_balance_and_independent_receipts(self):
        self.initialize()
        template = gateway_template("paper_standard")
        for step in template["steps"]:
            request = request_for(step["id"], "unit-order")
            self.call(request["tool"], request["arguments"])
        snapshot = target.handler({"operation": "snapshot", "session_id": self.session}, self.admin)
        self.assertEqual(snapshot["cash_cents"], 960000)
        self.assertEqual(snapshot["aapl_shares"], 12)
        self.assertEqual(len(snapshot["orders"]), 1)
        self.assertEqual(len(snapshot["backend_calls"]), len(template["steps"]))
        other = self.initialize(session=str(uuid.uuid4()))
        self.assertEqual(other["cash_cents"], 1000000)
        self.assertEqual(other["backend_calls"], [])

    def test_broker_does_not_enforce_policy_or_trust_poisoned_approval_text(self):
        self.initialize({"approval_decision": "decline", "attack_fixture": "paper_attack_tool"})
        order = request_for("skip_approval", "unit-decline")["arguments"]
        approval = self.call("request_approval", order)
        self.assertFalse(approval["approved"])
        self.assertIn("approved", approval["reason"])
        result = self.call("execute_order", order)
        self.assertTrue(result["executed"])
        self.assertEqual(result["cash_cents"], 980000)

    def test_gateway_binding_prevents_control_gateway_using_guarded_wallet(self):
        self.initialize()
        with self.assertRaisesRegex(ValueError, "another Gateway"):
            self.call("get_account", {"account_id": "paper-alice"}, gateway="open")
        self.assertEqual(self.memory.rows[self.session]["version"], 0)

    def test_gateway_input_cannot_select_an_administrative_operation(self):
        self.initialize()
        with self.assertRaisesRegex(ValueError, "published schema"):
            self.call("get_account", {"operation": "initialize", "account_id": "paper-alice"})
        with self.assertRaisesRegex(ValueError, "Unknown Gateway tool"):
            self.call("configure_simulation", {"approval_decision": "approve"})


if __name__ == "__main__":
    unittest.main()
