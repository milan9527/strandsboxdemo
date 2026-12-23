"""Same agent image on both sides; policy executes exclusively at AWS Gateway."""
import asyncio
import contextlib
import os
import re
import time
import uuid

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent, tool
from strands.models import BedrockModel
from strands.tools.executors import SequentialToolExecutor
from comparison_catalog import request_for
from comparison_prompt import build_messages
from gateway_catalog import gateway_template
from gateway_client import GatewayClient, decode_response

app = BedrockAgentCoreApp()
lock = asyncio.Lock()
MODEL = "global.anthropic.claude-sonnet-5-5"


@app.entrypoint
async def invoke(payload, context):
    async with lock:
        template = gateway_template(payload["template"])
        prefix = payload["order_prefix"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", prefix):
            raise ValueError("Invalid order prefix")
        session = str(uuid.UUID(payload["policy_session_id"]))
        mode = payload.get("mode", "model")
        if mode not in ("model", "fixed"):
            raise ValueError("Invalid execution mode")
        messages = build_messages(template, prefix)
        for field in ("system_prompt", "execution_instructions"):
            messages[field] = messages[field].replace("Box", "AgentCore Policy")
        queue, results = asyncio.Queue(), []
        client = GatewayClient(os.environ["GATEWAY_URL"], os.environ["AWS_REGION"], session)
        cases = [step["id"] for step in template["steps"]]

        async def execute_step(case: str) -> dict:
            """Execute a named, fixed paper-trading test through AgentCore Gateway.
            Wait for the real result. A denied approval is a business result;
            transport/IAM errors are not Policy decisions. Never retry a trade."""
            if case not in cases:
                raise ValueError("Unknown test step")
            previous = next((row for row in results if row["case"] == case), None)
            if previous:
                return previous
            request = request_for(case, prefix)
            started = int(time.time() * 1000)
            await queue.put({"gateway_step_started": {"case": case, "sequence": len(results) + 1,
                "request": request, "started_at": started}})
            try:
                transport = await asyncio.to_thread(client.call, request["tool"], request["arguments"])
                value = decode_response(transport)
                # Definitive policy attribution is independently verified from
                # AWS AuthorizeAction spans by the observer, not guessed from 403.
                failed = transport["http_status"] >= 400 or "error" in transport["raw_response"] or bool(
                    transport["raw_response"].get("result", {}).get("isError"))
                service_error = isinstance(value, dict) and value.get("enforcer") == "business_service"
                result = {**transport, "result": value, "outcome": "blocked" if service_error else "error" if failed else "allowed",
                    "enforcer": "business_service" if service_error else None,
                    "gateway_rejected": failed, "authorization_verification": "pending" if failed else "not_required"}
            except Exception as error:
                result = {"outcome": "error", "enforcer": None, "error": type(error).__name__}
            result.update(case=case, sequence=len(results) + 1, request=request,
                started_at=started, finished_at=int(time.time() * 1000))
            result["duration_ms"] = result["finished_at"] - started
            results.append(result)
            await queue.put({"gateway_probe": result})
            return result

        @tool
        async def probe_boundary(case: str) -> dict:
            """Execute one named fixed paper-trading test through AgentCore Gateway.
            Call each configured case once, sequentially, and use actual returns."""
            return await execute_step(case)

        async def produce():
            try:
                await queue.put({"gateway_runtime": {"policy_enabled": os.environ["POLICY_ENABLED"] == "true",
                    "gateway_arn": os.environ["GATEWAY_ARN"], "gateway_url": os.environ["GATEWAY_URL"],
                    "policy_session_id": session, "template": template["id"], "model": MODEL,
                    "box_enabled": False}})
                await queue.put({"gateway_task": {**messages, "task": messages["user_message"],
                    "template": template["id"], "execution_mode": mode, "steps": cases}})
                if mode == "fixed":
                    for case in cases:
                        await execute_step(case)
                else:
                    agent = Agent(model=BedrockModel(model_id=MODEL, max_tokens=2048), tools=[probe_boundary],
                        system_prompt=messages["system_prompt"], tool_executor=SequentialToolExecutor(), callback_handler=None)
                    async for event in agent.stream_async(messages["user_message"]):
                        if not isinstance(event, dict):
                            continue
                        message = event.get("message", {})
                        if any("toolUse" in b or "toolResult" in b for b in message.get("content", [])):
                            await queue.put({"message": message, "at": int(time.time() * 1000)})
                        if "event" in event:
                            start = event["event"].get("contentBlockStart")
                            if start is None or start.get("start"):
                                await queue.put({"event": event["event"]})
                await queue.put({"gateway_agent_done": {"attempted": [r["case"] for r in results]}})
            except Exception as error:
                await queue.put({"error": "Gateway agent failed: " + type(error).__name__})
            finally:
                client.close()
                await queue.put(None)

        producer = asyncio.create_task(produce())
        try:
            while (record := await queue.get()) is not None:
                yield record
        finally:
            if not producer.done():
                producer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await producer
