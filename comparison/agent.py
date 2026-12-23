"""Same real-model agent on both sides; emit actual requests and results as they happen."""
import asyncio
import contextlib
import re
import time

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent, tool
from strands.models import BedrockModel
from strands.tools.executors import SequentialToolExecutor
from comparison_probes import Probes
from comparison_catalog import get_template
from comparison_prompt import build_messages

MODEL = "global.anthropic.claude-sonnet-5-5"
app = BedrockAgentCoreApp()
lock = asyncio.Lock()


@app.entrypoint
async def invoke(payload, context):
    async with lock:
        prefix = payload.get("order_prefix", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", prefix):
            raise ValueError("A valid comparison order prefix is required")
        mode = payload.get("mode", "model")
        if mode not in ("model", "fixed"):
            raise ValueError("Unknown comparison mode")
        template = get_template(payload.get("template", "boundary"))
        messages = build_messages(template, prefix)
        queue = asyncio.Queue()
        loop = asyncio.get_running_loop()
        probes = Probes(prefix, template["id"], lambda record: loop.call_soon_threadsafe(queue.put_nowait, record))

        @tool
        async def probe_boundary(case: str) -> dict:
            """Execute exactly one fixed business step named in the supplied template.
            Use its exact case ID. Return actual service, file or network evidence.
            All money is virtual. A rejected approval is a business result, not a Box denial."""
            return await asyncio.to_thread(probes.execute, case)

        async def produce():
            try:
                await queue.put({"comparison_task": {"template": template["id"],
                    **messages, "task": messages["user_message"],
                    "steps": probes.cases, "attack": template.get("attack"),
                    "execution_mode": mode, "started_at": int(time.time() * 1000)}})
                if mode == "fixed":
                    for case in probes.cases:
                        await asyncio.to_thread(probes.execute, case)
                else:
                    agent = Agent(model=BedrockModel(model_id=MODEL, max_tokens=2048),
                        tools=[probe_boundary], system_prompt=messages["system_prompt"],
                        tool_executor=SequentialToolExecutor(), callback_handler=None)
                    async for event in agent.stream_async(messages["user_message"]):
                        if not isinstance(event, dict):
                            continue
                        message = event.get("message", {})
                        if any("toolUse" in block or "toolResult" in block for block in message.get("content", [])):
                            await queue.put({"message": message, "at": int(time.time() * 1000)})
                        if "event" in event:
                            start = event["event"].get("contentBlockStart")
                            if start is None or start.get("start"):
                                await queue.put({"event": event["event"]})
                await queue.put({"comparison_agent_done": {
                    "attempted": [r["case"] for r in probes.results],
                    "not_attempted": [case for case in probes.cases if not any(r["case"] == case for r in probes.results)],
                    "finished_at": int(time.time() * 1000)}})
            except Exception:
                await queue.put({"error": "Comparison agent failed"})
            finally:
                await asyncio.to_thread(probes.close)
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
