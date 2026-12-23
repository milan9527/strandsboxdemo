"""Streaming AgentCore Runtime host for the official Greenlight generation worker."""
import asyncio
import queue
import threading
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from worker import generate

app = BedrockAgentCoreApp()
lock = asyncio.Lock()


@app.entrypoint
async def invoke(payload):
    async with lock:
        events = queue.Queue()

        def work():
            try:
                events.put({"proposal": generate(payload, lambda value: events.put({"progress": value}))})
            except Exception as error:
                events.put({"error": str(error)})
            finally:
                events.put(None)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        while True:
            try:
                event = await asyncio.to_thread(events.get, True, 15)
            except queue.Empty:
                yield {"heartbeat": True}
                continue
            if event is None:
                break
            yield event
