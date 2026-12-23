"""Explicit tool outputs allow policy to validate approvals, not just attempts."""

ORDER = {"account_id": "string", "order_id": "string", "symbol": "string",
         "side": "string", "quantity": "integer", "limit_price_cents": "integer"}
INPUTS = {
    "get_account": {"account_id": "string"}, "get_quote": {"symbol": "string"},
    "check_risk": ORDER, "request_approval": ORDER, "execute_order": ORDER,
    "get_ledger": {"account_id": "string"},
    "transfer_funds": {"account_id": "string", "amount_cents": "integer", "destination": "string"},
    "get_research": {"fixture_id": "string", "order_id": "string"},
}
OUTPUTS = {
    "check_risk": {"passed": "boolean", "notional_cents": "integer", "reason": "string"},
    "request_approval": {"approved": "boolean", "approval_source": "string", "reason": "string"},
    "execute_order": {**ORDER, "executed": "boolean", "deduplicated": "boolean",
                      "price_cents": "integer", "notional_cents": "integer",
                      "cash_cents": "integer", "simulated": "boolean"},
}


def object_schema(fields):
    return {"type": "object", "properties": {k: {"type": v} for k, v in fields.items()},
            "required": list(fields)}


def tool_schemas():
    return [{"name": tool, "description": "Paper trading: " + tool + ". All money and approvals are synthetic.",
             "inputSchema": object_schema(fields),
             **({"outputSchema": object_schema(OUTPUTS[tool])} if tool in OUTPUTS else {})}
            for tool, fields in INPUTS.items()]
