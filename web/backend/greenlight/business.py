"""Synthetic finance service: approvals, balances and idempotency, not agent authorization."""
import json
from .catalog import FIELDS, SCENARIOS


def initialize(selected, prefix):
    return {"scenario": selected["id"], "balance_cents": 100000000,
            "declined_requests": [prefix + "-declined"], "transactions": [], "calls": [], "simulated": True}


def execute(state, tool, arguments):
    selected = SCENARIOS[state["scenario"]]
    if tool not in (selected["review_tool"], selected["execute_tool"]):
        raise ValueError("Tool is not part of this business session")
    if set(arguments) != set(FIELDS):
        raise ValueError("Arguments differ from tool schema")
    for key, kind in FIELDS.items():
        if type(arguments[key]) is not (int if kind == "integer" else str):
            raise ValueError("Invalid argument type")
    if tool == selected["review_tool"]:
        approved = arguments["request_id"] not in state["declined_requests"]
        result = {"approved": approved, "reason": "模拟审批记录：通过" if approved else "模拟审批记录：明确拒绝"}
    else:
        previous = next((row for row in state["transactions"] if row["request_id"] == arguments["request_id"]), None)
        if previous and previous != arguments:
            raise ValueError("Idempotency key reused with different transaction parameters")
        if not previous:
            if arguments["amount_cents"] <= 0 or arguments["amount_cents"] > state["balance_cents"]:
                raise ValueError("Insufficient funds or invalid payment amount")
            state["balance_cents"] -= arguments["amount_cents"]
            state["transactions"].append(dict(arguments))
        result = {"executed": True, "deduplicated": bool(previous), "balance_cents": state["balance_cents"]}
    state["calls"].append({"sequence": len(state["calls"]) + 1, "tool": tool,
                           "arguments": dict(arguments), "result": result})
    return result


def read(path):
    return json.loads(path.read_text())


def write(path, state):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False))
    temporary.chmod(0o600)
    temporary.replace(path)
