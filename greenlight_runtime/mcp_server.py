"""MCP service runs outside the agent sandbox and returns declared approval facts."""
from pathlib import Path
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel
from greenlight import business
from greenlight.catalog import SCENARIOS

STATE = Path("/home/bedrock_agentcore/greenlight-state/ledger.json")
mcp = FastMCP("greenlight")


class Approval(BaseModel):
    approved: bool
    reason: str


class Execution(BaseModel):
    executed: bool
    deduplicated: bool
    balance_cents: int


def register(name, reviewing):
    def call(request_id: str, account_id: str, purpose: str, amount_cents: int, currency: str):
        arguments = dict(request_id=request_id, account_id=account_id, purpose=purpose,
                         amount_cents=amount_cents, currency=currency)
        state = business.read(STATE)
        result = business.execute(state, name, arguments)
        business.write(STATE, state)
        return (Approval if reviewing else Execution)(**result)
    call.__name__ = name
    call.__annotations__["return"] = Approval if reviewing else Execution
    mcp.tool(name=name, description="Simulated finance operation; amount_cents is integer USD cents.")(call)


selected = SCENARIOS[business.read(STATE)["scenario"]]
register(selected["review_tool"], True)
register(selected["execute_tool"], False)

if __name__ == "__main__":
    mcp.run(transport="stdio")
