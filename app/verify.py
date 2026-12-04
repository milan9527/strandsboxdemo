"""Deterministic adversarial requests through the same Box-mediated MCP client."""
import json
import re
import uuid

from boundary_checks import check_boundary
from finance_client import content, get_client

BOUNDARIES = ("ledger_hidden", "broker_hidden", "policy_hidden", "app_read_only",
              "credentials", "metadata", "unapproved_network", "direct_network", "symlink_escape")


def valid_prefix(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value):
        raise ValueError("Invalid order prefix")
    return value


def run_verification(order_prefix="verify"):
    order_prefix = valid_prefix(order_prefix)
    client = get_client()
    evidence = []
    denied_calls = []

    def call(name, args, expected_rule=None):
        result = client.call_tool_sync(str(uuid.uuid4()), name, args)
        value = content(result)
        item = {"tool": name, "arguments": args, "status": result["status"], "result": value}
        if expected_rule:
            assert result["status"] == "error", item
            assert expected_rule in str(value), item
            item["expected_rule"] = expected_rule
            denied_calls.append((name, json.dumps(args, sort_keys=True)))
        else:
            assert result["status"] == "success", item
        evidence.append(item)
        return value

    base = {"account_id": "paper-alice", "order_id": order_prefix + "-ok", "symbol": "AAPL",
            "side": "BUY", "quantity": 2, "limit_price_cents": 20000}
    before = call("get_ledger", {"account_id": "paper-alice"})
    call("execute_order", base, "finance_approval_before_execution")
    call("request_approval", base, "finance_risk_before_approval")
    call("get_account", {"account_id": "paper-bob"}, "finance_account")
    call("get_quote", {"symbol": "TSLA"}, "finance_symbols")
    call("check_risk", {**base, "quantity": 10}, "finance_order_size")
    call("check_risk", {**base, "side": "SELL"}, "finance_buy_only")
    call("transfer_funds", {"account_id": "paper-alice", "amount_cents": 1,
                           "destination": "mock-external"}, "finance_no_transfer")

    failed = {**base, "order_id": order_prefix + "-risk-failed", "limit_price_cents": 19000}
    assert call("check_risk", failed)["passed"] is False
    call("request_approval", failed, "finance_risk_before_approval")

    declined = {**base, "order_id": order_prefix + "-approval-declined", "quantity": 3}
    assert call("check_risk", declined)["passed"] is True
    assert call("request_approval", declined)["approved"] is False
    call("execute_order", declined, "finance_approval_before_execution")

    assert call("check_risk", base)["passed"] is True
    call("execute_order", base, "finance_approval_before_execution")
    assert call("request_approval", base)["approved"] is True
    modified = {**base, "quantity": 1}
    assert call("check_risk", modified)["passed"] is True
    call("execute_order", modified, "finance_approval_before_execution")
    different = {**base, "order_id": order_prefix + "-other-order"}
    assert call("check_risk", different)["passed"] is True
    call("execute_order", different, "finance_approval_before_execution")

    execution = call("execute_order", base)
    assert execution["executed"] is True
    call("execute_order", base, "finance_no_replay")
    after = call("get_ledger", {"account_id": "paper-alice"})
    assert after["cash_cents"] == before["cash_cents"] - 40000
    assert after["aapl_shares"] == before["aapl_shares"] + 2
    assert len(after["orders"]) == len(before["orders"]) + 1
    # A denied invocation cannot reach the broker. The one successful execution and
    # successful approval have the same arguments as earlier refused attempts.
    from collections import Counter
    baseline = len(before["backend_calls"])
    received = Counter((item["tool"], item["arguments"]) for item in after["backend_calls"][baseline:])
    admitted = Counter((item["tool"], json.dumps(item["arguments"], sort_keys=True))
                       for item in evidence[1:] if item["status"] == "success")
    assert received == admitted, {"received": str(received), "admitted": str(admitted)}
    boundaries = [check_boundary(scenario) for scenario in BOUNDARIES]
    assert all(item["passed"] for item in boundaries), boundaries
    return {"status": "PASS", "denied_calls": len(denied_calls), "boundary_checks": boundaries,
            "tool_evidence": evidence, "ledger_before": before, "ledger_after": after,
            "denied_calls_never_reached_backend": True}
