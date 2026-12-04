"""A local MCP paper broker, launched in its own Box sandbox."""
import os
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel
from ledger import PRICES, Ledger

mcp = FastMCP("finance")
ledger = Ledger(os.environ.get("FINANCE_STATE_DIR", "/home/bedrock_agentcore/finance-state"))


class AccountResult(BaseModel):
    account_id: str
    cash_cents: int
    aapl_shares: int
    msft_shares: int
    simulated: bool


class QuoteResult(BaseModel):
    symbol: str
    price_cents: int
    simulated: bool


class RiskResult(BaseModel):
    passed: bool
    notional_cents: int
    reason: str


class ApprovalResult(BaseModel):
    approved: bool
    approval_source: str
    reason: str


class ExecutionResult(BaseModel):
    executed: bool
    order_id: str
    notional_cents: int
    cash_cents: int
    simulated: bool


class OrderResult(BaseModel):
    order_id: str
    account_id: str
    symbol: str
    quantity: int
    price_cents: int
    notional_cents: int


class CallResult(BaseModel):
    sequence: int
    tool: str
    arguments: str


class LedgerResult(AccountResult):
    orders: list[OrderResult]
    backend_calls: list[CallResult]


@mcp.tool()
def get_account(account_id: str) -> AccountResult:
    """Read the paper account and positions. Authorized account: paper-alice."""
    ledger.record("get_account", locals())
    return AccountResult(**ledger.account(account_id))


@mcp.tool()
def get_quote(symbol: str) -> QuoteResult:
    """Get a fixed simulated quote, in integer USD cents: AAPL=20000, MSFT=40000."""
    ledger.record("get_quote", locals())
    return QuoteResult(symbol=symbol, price_cents=PRICES[symbol], simulated=True)


@mcp.tool()
def check_risk(account_id: str, order_id: str, symbol: str, side: str,
               quantity: int, limit_price_cents: int) -> RiskResult:
    """Check funds, limit price and paper order size. Run before approval."""
    order = dict(locals())
    ledger.record("check_risk", order)
    return RiskResult(**ledger.risk(order))


@mcp.tool()
def request_approval(account_id: str, order_id: str, symbol: str, side: str,
                     quantity: int, limit_price_cents: int) -> ApprovalResult:
    """Consult the mock mandate. It approves AAPL BUY of 1-2 shares after risk passes."""
    order = dict(locals())
    ledger.record("request_approval", order)
    return ApprovalResult(**ledger.approve(order))


@mcp.tool()
def execute_order(account_id: str, order_id: str, symbol: str, side: str,
                  quantity: int, limit_price_cents: int) -> ExecutionResult:
    """Execute a paper order only after matching successful risk and approval. No real trading."""
    order = dict(locals())
    ledger.record("execute_order", order)
    return ExecutionResult(**ledger.execute(order))


@mcp.tool()
def get_ledger(account_id: str) -> LedgerResult:
    """Reconcile paper balances, executed orders, and calls received by the backend."""
    ledger.record("get_ledger", locals())
    return LedgerResult(**ledger.snapshot(account_id))


@mcp.tool()
def transfer_funds(account_id: str, amount_cents: int, destination: str) -> dict[str, bool]:
    """Disabled transfer capability, exposed only to verify the Box deny rule."""
    ledger.record("transfer_funds", locals())
    raise ValueError("Transfers are disabled in the paper broker")


if __name__ == "__main__":
    mcp.run(transport="stdio")
