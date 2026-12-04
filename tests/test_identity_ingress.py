"""The trusted ingress must not start Box for absent or rejected identities."""
import asyncio
import importlib
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
ingress = importlib.import_module("identity_runtime")


class IdentityIngressTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        ingress.lock = asyncio.Lock()

    async def test_payload_identity_cannot_replace_attestation(self):
        with patch("bedrock_agentcore.runtime.BedrockAgentCoreContext._get_workload_identity_context", return_value=None), \
             patch.object(ingress, "identity_evidence") as evidence, \
             patch.object(ingress, "start_box", new_callable=AsyncMock) as start:
            with self.assertRaisesRegex(RuntimeError, "attested IAM workload identity"):
                async for _ in ingress.invoke({"mode": "verify", "agent_id": "claimed-finance-agent"}, None):
                    pass
        evidence.assert_not_called()
        start.assert_not_awaited()

    async def test_rejected_resource_identity_cannot_start_trading(self):
        seen = []
        with patch("bedrock_agentcore.runtime.BedrockAgentCoreContext._get_workload_identity_context", return_value="opaque"), \
             patch.object(ingress, "identity_evidence", return_value={"verified": False}), \
             patch.object(ingress, "start_box", new_callable=AsyncMock) as start:
            with self.assertRaisesRegex(RuntimeError, "resource verification failed"):
                async for item in ingress.invoke({"mode": "verify"}, None):
                    seen.append(item)
        self.assertEqual(seen, [{"identity": {"verified": False}}])
        start.assert_not_awaited()

    async def test_missing_sdk_endpoint_cannot_fall_back_to_ambient_credentials(self):
        with patch.object(ingress, "box", None), patch.dict(os.environ, {}, clear=True), \
             patch("asyncio.create_subprocess_exec", new_callable=AsyncMock) as process:
            with self.assertRaisesRegex(RuntimeError, "credential endpoint unavailable"):
                await ingress.start_box()
        process.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
