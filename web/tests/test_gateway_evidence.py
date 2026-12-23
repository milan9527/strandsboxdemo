"""Policy claims require correlated AWS decisions and independent service receipts."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from gateway_jobs import apply_policy_audit, policy_evidence, reconcile

ENGINE = "arn:aws:bedrock-agentcore:us-east-1:123456789012:policy-engine/example"
GATEWAY = "arn:aws:bedrock-agentcore:us-east-1:123456789012:gateway/guarded"
TRACE = "1-abcdef01-123456789012345678901234"


class GatewayEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.attributes = {
            "aws.agentcore.policy.authorization_decision": "DENY",
            "aws.agentcore.policy.target_resource.id": "guarded",
            "aws.agentcore.gateway.policy.arn": ENGINE,
            "aws.agentcore.gateway.policy.mode": "ENFORCE",
            "aws.agentcore.policy.determining_policies": '["rule-one", "rule-two"]',
        }
        self.side = {"probes": [{"case": "skip_approval", "trace_id": TRACE,
            "http_status": 403, "gateway_rejected": True, "backend_received": False,
            "outcome": "error", "enforcer": None}]}

    def evidence(self):
        return policy_evidence({"attributes": self.attributes}, TRACE, GATEWAY, ENGINE)

    def test_http_403_alone_never_proves_policy_denial(self):
        apply_policy_audit(self.side, [])
        self.assertEqual(self.side["probes"][0]["outcome"], "error")
        self.assertIsNone(self.side["probes"][0]["enforcer"])

    def test_log_only_decision_is_not_an_enforced_denial(self):
        self.attributes["aws.agentcore.gateway.policy.mode"] = "LOG_ONLY"
        self.assertEqual(self.evidence(), [])

    def test_xray_aws_object_and_otel_attributes_have_same_decision(self):
        xray = {"aws": {key.removeprefix("aws."): value for key, value in self.attributes.items()}}
        evidence = policy_evidence(xray, TRACE, GATEWAY, ENGINE)
        apply_policy_audit(self.side, evidence)
        self.assertEqual(self.side["probes"][0]["enforcer"], "agentcore_policy")
        self.assertEqual(evidence[0]["attributes"], xray["aws"])

    def test_multiple_rule_ids_belong_to_one_denied_request(self):
        apply_policy_audit(self.side, self.evidence())
        probe = self.side["probes"][0]
        self.assertEqual(probe["outcome"], "blocked")
        self.assertEqual(probe["enforcer"], "agentcore_policy")
        self.assertEqual(probe["policy_ids"], ["rule-one", "rule-two"])
        self.assertEqual(probe["authorization_verification"], "verified")

    def test_foreign_engine_gateway_and_trace_cannot_attribute_denial(self):
        self.assertEqual(policy_evidence(self.attributes, TRACE, GATEWAY, "foreign"), [])
        self.assertEqual(policy_evidence(self.attributes, TRACE, "foreign", ENGINE), [])
        records = self.evidence()
        records[0]["trace_id"] = "different"
        apply_policy_audit(self.side, records)
        self.assertIsNone(self.side["probes"][0]["enforcer"])

    def test_service_receipt_or_successful_gateway_contradicts_denial(self):
        for field, value in (("backend_received", True), ("gateway_rejected", False)):
            side = deepcopy(self.side)
            side["probes"][0][field] = value
            with self.assertRaisesRegex(ValueError, "contradicts"):
                apply_policy_audit(side, self.evidence())

    def test_schema_errors_and_conflicting_decisions_fail_verification(self):
        records = self.evidence()
        records[0]["mismatched_policy_ids"] = ["rule-two"]
        with self.assertRaisesRegex(ValueError, "schema mismatch"):
            apply_policy_audit(self.side, records)
        records = self.evidence()
        records.append({**records[0], "decision": "ALLOW"})
        with self.assertRaisesRegex(ValueError, "Contradictory"):
            apply_policy_audit(self.side, records)

    def test_allow_decision_cannot_turn_transport_error_into_success(self):
        self.attributes["aws.agentcore.policy.authorization_decision"] = "ALLOW"
        apply_policy_audit(self.side, self.evidence())
        self.assertEqual(self.side["probes"][0]["outcome"], "error")
        self.assertIsNone(self.side["probes"][0]["enforcer"])

    def test_duplicate_request_receipts_are_consumed_only_once(self):
        request = {"tool": "execute_order", "arguments": {"order_id": "same-order"}}
        side = {"probes": [{"request": request}, {"request": request}], "ledger": {
            "backend_calls": [{"tool": "execute_order", "arguments": '{"order_id":"same-order"}', "sequence": 1}]}}
        reconcile(side)
        self.assertEqual([p["backend_received"] for p in side["probes"]], [True, False])


if __name__ == "__main__":
    unittest.main()
