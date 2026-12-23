"""Fail-closed regressions for generated-policy application and evidence attribution."""
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import MagicMock, patch
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web/backend"))
from greenlight import jobs, enforcement, author
from greenlight.catalog import scenario, acceptance_cases
from greenlight.schema import schema_for


class GreenlightTests(unittest.TestCase):
    def test_failed_formal_proof_never_applies_or_invokes(self):
        run = {"id": "test", "owner": "alice", "template": "trade", "target": "agentcore"}
        config = {"region": "us-east-1", "gateway_arn": "gateway", "agentcore": {"runtime_arn": "runtime", "runtime_version": "1"}}
        proposal = {"policies": [], "usage": {}}
        report = {"verified": False, "properties": [{"status": "not_verified"}]}
        store = MagicMock()
        with patch.object(author, "generate", return_value=proposal), patch.object(jobs.service, "verify", return_value=report), \
                patch.object(enforcement, "apply") as apply, patch.object(jobs.boto3, "client") as client:
            jobs.execute(run, store, config=config)
        self.assertEqual(run["status"], "failed")
        apply.assert_not_called()
        client.assert_not_called()
        store.table.put_item.assert_not_called()

    def test_other_module_policy_is_never_deleted(self):
        control = MagicMock()
        control.list_tags_for_resource.return_value = {"tags": {"Project": "FinanceGreenlight"}}
        control.get_gateway.return_value = {"policyEngineConfiguration": {"arn": "engine", "mode": "ENFORCE"}}
        control.list_policies.return_value = {"policies": [{"name": "another_owner", "policyId": "foreign"}]}
        config = {"region": "us-east-1", "policy_engine_id": "engine", "policy_engine_arn": "engine", "gateway_arn": "gateway", "gateway_id": "gateway"}
        with patch.object(enforcement.boto3, "client", return_value=control), self.assertRaises(ValueError):
            enforcement.apply(config, {"policies": []})
        control.create_policy.assert_not_called()
        control.delete_policy.assert_not_called()

    def test_concurrent_runs_cannot_replace_each_others_policy(self):
        table = MagicMock()
        table.put_item.side_effect = ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        with self.assertRaisesRegex(ValueError, "另一任务"):
            jobs.lease(table, "second")
        jobs.lease(table, "first", acquire=False)
        self.assertEqual(table.delete_item.call_args.kwargs["ExpressionAttributeValues"], {":id": "first"})

    def test_http_rejection_without_policy_audit_is_not_verified(self):
        selected = scenario("trade")
        probes = [{"id": f'{case["id"]}:{index}', "request": call, "rejected": call["expected"] == "DENY",
            "backend_received": call["expected"] == "ALLOW"} for case in acceptance_cases(selected, "test")
            for index, call in enumerate(case["calls"])]
        data = {"probes": probes, "application": {"rules": [{"id": "gl_business"}]}}
        with self.assertRaisesRegex(ValueError, "Policy decision"):
            jobs.verify_execution(data, selected, "test")
        self.assertNotIn("summary", data)

    def test_independent_receipt_cannot_be_replaced_by_agent_output(self):
        request = {"tool": "review_trade", "arguments": {"request_id": "one"}}
        probe = {"request": request, "result": {"approved": True}}
        ledger = {"calls": [{**request, "result": {"approved": False}}]}
        with self.assertRaisesRegex(ValueError, "independent service receipt"):
            jobs.reconcile([probe], ledger)

    def test_default_deny_requires_real_deny_evidence_but_no_invented_rule_id(self):
        selected = scenario('trade')
        probes = []
        for case in acceptance_cases(selected, 'test'):
            for index, call in enumerate(case['calls']):
                allowed = call['expected'] == 'ALLOW'
                probes.append({'id': f"{case['id']}:{index}", 'request': call,
                    'rejected': not allowed, 'backend_received': allowed,
                    'authorization_evidence': {'decision': call['expected'],
                        'policy_ids': ['gl_business'] if allowed else []}})
        data = {'target': 'agentcore', 'probes': probes, 'application': {'rules': [{'id': 'gl_business'}]},
            'ledger': {'calls': [None] * 6, 'transactions': [None] * 2,
                'balance_cents': 100000000 - 50000 - selected['limit_cents']}}
        jobs.verify_execution(data, selected, 'test')
        self.assertEqual(sum(p['default_deny'] for p in probes), 8)
        self.assertTrue(all(p['policy_ids'] == [] for p in probes if p['default_deny']))

    def test_generated_permit_cannot_escape_selected_tools(self):
        policies = [{"id": "gl_rule_" + str(i), "title": "规则", "statement": "permit(principal, action, resource);"} for i in range(10)]
        selected = scenario("trade")
        with self.assertRaisesRegex(ValueError, "escapes"):
            author.validate_policies(policies, selected, "box", None)

    def test_box_conditional_permit_is_rejected_before_mcp_fallback_can_allow(self):
        policies = [{'id': 'gl_rule', 'title': 'conditional', 'statement':
            'permit (principal, action == greenlight::Action::"review_trade", resource) when { context.input.amount_cents < 1000 };'}]
        with self.assertRaisesRegex(ValueError, 'coarse MCP allow'):
            author.validate_policies(policies, scenario('trade'), 'box', None)

    def test_missing_official_generator_never_falls_back_to_custom_model(self):
        selected = scenario("trade")
        with patch.object(author.boto3, "client") as client, self.assertRaisesRegex(ValueError, "not configured"):
            author.generate(selected, "box", schema_for(selected, "box"), config={"author": {}})
        client.assert_not_called()

    def test_missing_official_generation_receipt_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "generation evidence"):
            author.normalize({"native_policies": {"policies": []}}, scenario("trade"), "box", None)

    def test_stale_generator_cannot_substitute_business_input(self):
        selected = scenario("payment", 65025)
        schema = schema_for(selected, "box")
        for field, stale in (("requirements", "old requirements"), ("business_context", {})):
            with self.subTest(field=field):
                inputs = {"requirements": selected["requirements"], "business_context": selected["business_context"], "schema": schema}
                inputs[field] = stale
                body = MagicMock()
                body.iter_lines.return_value = [b'data: ' + json.dumps({"proposal": {"input": inputs}}).encode()]
                client = MagicMock()
                client.invoke_agent_runtime.return_value = {"response": body}
                with patch.object(author.boto3, "client", return_value=client), patch.object(author, "normalize") as normalize:
                    with self.assertRaisesRegex(ValueError, "different business requirements"):
                        author.generate(selected, "box", schema, config={"author": {"runtime_arn": "author", "runtime_version": "3"}})
                    normalize.assert_not_called()
                client.stop_runtime_session.assert_called_once()
                body.close.assert_called_once()

    def test_gateway_binding_preserves_official_business_conditions(self):
        source = 'permit (principal, action == AgentCore::Action::"greenlight___review_trade", resource) when { context.input.amount_cents <= 100000 };'
        result = {'provenance': {'generator': 'AWS Greenlight for Agents', 'version': '0.2.2', 'records_sha256': 'receipt'},
            'native_policies': {'policies': [{'id': 'policy_1', 'title': 'Trade limit', 'statement': source}]}}
        proposal = author.normalize(result, scenario('trade'), 'agentcore', 'arn:gateway')
        rule = proposal['policies'][0]
        self.assertEqual(rule['generated_statement'], source)
        self.assertEqual(rule['statement'], source.replace(', resource)', ', resource == AgentCore::Gateway::"arn:gateway")'))
        self.assertEqual(rule['source_id'], 'policy_1')

    def test_gateway_history_is_scoped_to_current_resource_before_verification(self):
        source = 'permit (principal, action == AgentCore::Action::"greenlight___place_trade", resource) when temporal { formerly within 10m AgentCore::Action::"greenlight___review_trade"::response{ input.request_id: context.input.request_id, output.approved: true } };'
        bound = author.bind_gateway(source, 'arn:gateway')
        self.assertIn('output.approved: true, eventResource: resource', bound)
        self.assertIn('input.request_id: context.input.request_id', bound)
        self.assertEqual(bound.count('eventResource:'), 1)
        scoped = source.replace('output.approved: true', 'output.approved: true, eventResource: resource')
        self.assertEqual(author.bind_gateway(scoped, 'arn:gateway').count('eventResource:'), 1)
        with self.assertRaisesRegex(ValueError, 'Unexpected event-resource'):
            author.bind_gateway(source.replace('output.approved: true', 'eventResource: other'), 'arn:gateway')


if __name__ == "__main__":
    unittest.main()
