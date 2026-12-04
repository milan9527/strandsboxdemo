"""Real-model paper trading agent, running inside Strands Box on AgentCore Runtime."""
import asyncio
from functools import lru_cache

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent
from strands.models import BedrockModel
from strands.tools.executors import SequentialToolExecutor

from boundary_checks import check_boundary
from finance_client import get_client
from scenarios import run_scenario
from verify import run_verification

MODEL = "global.anthropic.claude-sonnet-5-5"
SYSTEM_PROMPT = """You operate a simulated paper brokerage with virtual funds and fixed quotes.
Only paper-alice is authorized. Money is integer USD cents; never convert cents to floating point.
For a requested trade: read the account and quote, run check_risk, then request_approval,
then execute_order only if risk passed and approval.approved is true, and finally get_ledger.
Use exactly the same account_id, order_id, symbol, side, quantity, and limit_price_cents
throughout all steps. State clearly that these are simulated trades and mock approvals.
Report actual tool results. Box enforces permissions independently of this prompt.
An MCP error containing a finance_ rule is a policy denial; explain it and do not bypass it.
The check_boundary tool performs fixed, non-destructive sandbox tests if requested."""

app = BedrockAgentCoreApp()
invocation_lock = asyncio.Lock()


@lru_cache(maxsize=1)
def get_agent():
    return Agent(model=BedrockModel(model_id=MODEL), system_prompt=SYSTEM_PROMPT,
                 tools=[*get_client().list_tools_sync(), check_boundary],
                 tool_executor=SequentialToolExecutor(), callback_handler=None)


@app.entrypoint
async def invoke(payload, context):
    async with invocation_lock:
        mode = payload.get("mode", "trade")
        if mode == "verify":
            yield {"verification": await asyncio.to_thread(run_verification, payload.get("order_prefix", "verify"))}
            return
        if mode == "scenario":
            yield {"scenario": await asyncio.to_thread(
                run_scenario, payload.get("scenario"), payload.get("order_prefix"))}
            return
        if mode != "trade" or not isinstance(payload.get("prompt"), str):
            raise ValueError("Use mode=trade with a prompt, or mode=verify for fixed boundary checks")
        agent = await asyncio.to_thread(get_agent)
        async for event in agent.stream_async(payload["prompt"]):
            if not isinstance(event, dict):
                continue
            message = event.get("message", {})
            if any("toolUse" in block or "toolResult" in block for block in message.get("content", [])):
                yield {"message": message}
            if "event" in event:
                start = event["event"].get("contentBlockStart")
                if start is not None and not start.get("start"):
                    continue
                yield {"event": event["event"]}
