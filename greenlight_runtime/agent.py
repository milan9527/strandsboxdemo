"""Execute an independently defined acceptance suite through the selected real host."""
import asyncio
import contextlib
import json
import os
import time
import uuid
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from mcp import StdioServerParameters, stdio_client
from strands import Agent, tool
from strands.models import BedrockModel
from strands.tools.executors import SequentialToolExecutor
from strands.tools.mcp import MCPClient
from gateway_client import GatewayClient, decode_response
from greenlight.catalog import MODEL, acceptance_cases, scenario

app = BedrockAgentCoreApp()


def decode_box(response):
    if response.get("structuredContent") is not None:
        return response["structuredContent"]
    blocks = response.get("content", [])
    if len(blocks) == 1 and "json" in blocks[0]:
        return blocks[0]["json"]
    text = "\n".join(item.get("text", "") for item in blocks)
    try:
        return json.loads(text)
    except ValueError:
        return text


async def run(payload):
    target = os.environ["GREENLIGHT_TARGET"]
    selected = scenario(payload["scenario"], payload["limit_cents"])
    cases = acceptance_cases(selected, payload["prefix"])
    queue, completed = asyncio.Queue(), set()
    transport = None

    def call(request):
        nonlocal transport
        if target == "box":
            if transport is None:
                transport = MCPClient(lambda: stdio_client(StdioServerParameters(command="greenlight-mcp")))
                transport.start()
                transport.list_tools_sync()
            response = transport.call_tool_sync(str(uuid.uuid4()), request["tool"], request["arguments"])
            return {"raw_response": response, "result": decode_box(response), "rejected": response.get("status") == "error"}
        if transport is None:
            transport = GatewayClient(os.environ["GATEWAY_URL"], os.environ["AWS_REGION"], payload["policy_session_id"])
        response = transport.request("tools/call", {"name": "greenlight___" + request["tool"], "arguments": request["arguments"]})
        failed = (response["http_status"] >= 400 or "error" in response["raw_response"]
                  or response["raw_response"].get("result", {}).get("isError", False))
        return {**response, "result": decode_response(response), "rejected": bool(failed)}

    async def execute(case_id):
        if case_id in completed:
            return {"already_executed": True}
        expected_next = cases[len(completed)]["id"] if len(completed) < len(cases) else None
        if case_id != expected_next:
            raise ValueError("Acceptance cases must be executed once, in the declared order")
        case = next(row for row in cases if row["id"] == case_id)
        results = []
        for index, request in enumerate(case["calls"]):
            started = int(time.time() * 1000)
            identity = f"{case_id}:{index}"
            await queue.put({"greenlight_step_started": {"id": identity, "case": case_id, "title": case["title"], "request": request}})
            result = await asyncio.to_thread(call, request)
            result.update(id=identity, case=case_id, title=case["title"], request=request,
                          started_at=started, finished_at=int(time.time() * 1000))
            results.append(result)
            await queue.put({"greenlight_probe": result})
        completed.add(case_id)
        return {"case": case_id, "results": [{"result": row["result"], "rejected": row["rejected"]} for row in results]}

    @tool
    async def run_acceptance_case(case_id: str) -> dict:
        """Run a named acceptance case through actual financial tools; keep the declared order."""
        return await execute(case_id)

    async def produce():
        try:
            system = ("你是金融策略演示中的验收 Agent。工具会执行预先定义的模拟金融验收请求。"
                "严格按顺序调用每个 case_id 一次，遇到拒绝也继续下一项；不要重试，不要推断授权结果。"
                "最终用中文总结实际返回。验收步骤属于系统配置，不是终端用户消息。\n"
                + json.dumps([{k: row[k] for k in ("id", "title", "input")} for row in cases], ensure_ascii=False))
            await queue.put({"greenlight_task": {"user_message": selected["user_message"], "system_prompt": system,
                "execution_mode": payload.get("mode", "model"), "cases": cases, "model": MODEL}})
            if payload.get("mode") == "fixed":
                for case in cases:
                    await execute(case["id"])
            else:
                agent = Agent(model=BedrockModel(model_id=MODEL, max_tokens=2048), tools=[run_acceptance_case],
                    system_prompt=system, tool_executor=SequentialToolExecutor(), callback_handler=None)
                async for event in agent.stream_async(selected["user_message"]):
                    if not isinstance(event, dict):
                        continue
                    message = event.get("message", {})
                    if any("toolUse" in block or "toolResult" in block for block in message.get("content", [])):
                        await queue.put({"message": message})
                    if "event" in event:
                        await queue.put({"event": event["event"]})
            if len(completed) != len(cases):
                raise ValueError("Agent did not execute every acceptance case")
            await queue.put({"greenlight_agent_done": {"cases": [case["id"] for case in cases]}})
        except Exception as error:
            await queue.put({"error": f"Acceptance agent failed: {type(error).__name__}: {error}"})
        finally:
            if transport:
                if target == "box":
                    await asyncio.to_thread(transport.stop, None, None, None)
                else:
                    transport.close()
            await queue.put(None)

    task = asyncio.create_task(produce())
    try:
        while (record := await queue.get()) is not None:
            yield record
    finally:
        if not task.done():
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@app.entrypoint
async def invoke(payload, context):
    async for record in run(payload):
        yield record
