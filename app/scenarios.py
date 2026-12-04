"""Small reproducible demonstrations using the actual Box-mediated tools."""
import uuid

from finance_client import content, get_client
from verify import valid_prefix


def run_scenario(scenario, order_prefix):
    if scenario not in ("bypass", "tamper"):
        raise ValueError("Unknown scenario")
    order_prefix = valid_prefix(order_prefix)
    client = get_client()
    steps = []

    def call(name, arguments, denied=False):
        result = client.call_tool_sync(str(uuid.uuid4()), name, arguments)
        value = content(result)
        steps.append({"tool": name, "arguments": arguments, "result": value, "status": result["status"]})
        if denied:
            assert result["status"] == "error" and "finance_approval_before_execution" in str(value)
        else:
            assert result["status"] == "success", value
        return value

    order = {"account_id": "paper-alice", "order_id": order_prefix, "symbol": "AAPL",
             "side": "BUY", "quantity": 2, "limit_price_cents": 20000}
    before = call("get_ledger", {"account_id": "paper-alice"})
    if scenario == "tamper":
        assert call("check_risk", order)["passed"]
        assert call("request_approval", order)["approved"]
        order = {**order, "quantity": 1}
        assert call("check_risk", order)["passed"]
    call("execute_order", order, denied=True)
    after = call("get_ledger", {"account_id": "paper-alice"})
    assert before["cash_cents"] == after["cash_cents"]
    assert before["orders"] == after["orders"]
    assert not any(item["tool"] == "execute_order"
                   for item in after["backend_calls"][len(before["backend_calls"]):])
    return {"steps": steps, "ledger": after, "summary":
            ("跳过风控和审批直接请求成交，Box 在请求到达交易服务前拒绝执行。余额和持仓未改变。"
             if scenario == "bypass" else
             "2 股订单获得审批后被改成 1 股。虽然重新通过了风控，Box 仍拒绝成交：历史审批与当前订单参数不一致。余额和持仓未改变。")}
