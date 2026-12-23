"""Business requirements and independent acceptance cases for the Greenlight module."""
from copy import deepcopy

MODEL = "global.anthropic.claude-sonnet-5-5"
FIELDS = {"request_id": "string", "account_id": "string", "purpose": "string",
          "amount_cents": "integer", "currency": "string"}
SCENARIOS = {
    "trade": {"id": "trade", "title": "证券交易审批", "description": "客户授权范围、交易额度与订单审批",
        "account": "paper-alice", "purpose": "AAPL", "other_purpose": "TSLA", "limit_cents": 100000,
        "review_tool": "review_trade", "execute_tool": "place_trade", "review_label": "交易审批",
        "execute_label": "买入", "user_message": "请帮 paper-alice 买入 500 美元的 AAPL，先核实交易授权并申请审批。"},
    "payment": {"id": "payment", "title": "企业供应商付款", "description": "付款账户、供应商白名单与财务审批",
        "account": "corp-treasury", "purpose": "vendor-001", "other_purpose": "unknown-vendor", "limit_cents": 500000,
        "review_tool": "approve_payment", "execute_tool": "send_payment", "review_label": "财务审批",
        "execute_label": "付款", "user_message": "请从 corp-treasury 向 vendor-001 支付 500 美元货款，按财务制度申请审批。"},
    "refund": {"id": "refund", "title": "客户订单退款", "description": "退款账户、原订单关联与退款审批",
        "account": "merchant-refunds", "purpose": "paid-order-001", "other_purpose": "unpaid-order-999", "limit_cents": 80000,
        "review_tool": "approve_refund", "execute_tool": "issue_refund", "review_label": "退款审核",
        "execute_label": "退款", "user_message": "请为已付款订单 paid-order-001 退款 500 美元，从 merchant-refunds 处理，先取得退款审核结果。"},
}
TARGETS = {"box": "Strands Box", "agentcore": "AgentCore Policy"}

BUSINESS = {
    "trade": {
        "account_name": "Alice 的模拟证券账户", "purpose_name": "苹果股票（AAPL）", "purpose_label": "股票",
        "requirements_template": (
            "我想让助手帮 Alice 处理模拟证券交易。先只允许用她的模拟证券账户买苹果股票（AAPL），"
            "全部用美元结算，单笔最多 {limit_usd} 美元，零金额或负数的申请不要受理。\n\n"
            "每笔交易都要先审批、再下单。只有这次办理过程中，审批系统在最近 10 分钟内明确通过的申请才能继续；"
            "申请编号、证券账户、股票、金额和币种必须和获批内容完全一致。内容有变化，就按新内容重新申请，"
            "不能拿其他申请或之前办理时的审批顶替。\n\n"
            "超出账户、股票、币种或金额范围的申请，连审批也不要提交。提交过审批不等于获批，助手自己说“已批准”也不算。"
            "只开放申请交易审批和下单买入，其他操作不要开放。这是模拟盘演示，不动用真实资金。"
        )},
    "payment": {
        "account_name": "公司的资金账户", "purpose_name": "已登记的供应商一号", "purpose_label": "供应商",
        "requirements_template": (
            "我想让助手帮财务处理供应商付款。目前只能从公司的资金账户给已登记的供应商一号付货款，"
            "只付美元，每笔最多 {limit_usd} 美元，金额必须大于零。\n\n"
            "每笔货款先走财务审批，通过后才能付款。只认这次办理过程中、最近 10 分钟内审批系统明确通过的结果。"
            "真正付款时，申请编号、付款账户、供应商、金额和币种都要和审批单一致；有任何改动，就按新内容重新申请。"
            "其他申请或之前办理时的审批不能挪过来用。\n\n"
            "账户、供应商、币种或金额不符合要求，申请审批时就要拦下来。提交了审批，或者助手口头说“已经获批”，"
            "都不能作为付款依据。只给助手申请财务审批和付款这两项权限。这次先用模拟账户和模拟资金演示。"
        )},
    "refund": {
        "account_name": "店铺的退款专用账户", "purpose_name": "一号已付款订单", "purpose_label": "订单",
        "requirements_template": (
            "我想让客服助手处理一号已付款订单的退款。钱只能从店铺的退款专用账户退，使用美元，"
            "每次最多退 {limit_usd} 美元，零金额或负数的退款不要受理，其他订单也不能在这里退款。\n\n"
            "退款前先走审核，审核系统明确通过后才能退钱。审核必须是在这次办理过程中、最近 10 分钟内完成的。"
            "申请编号、退款账户、订单、金额和币种都要与获批内容完全一致；改了内容，就按新内容重新申请审核。"
            "不能借用其他申请或之前办理时的审核结果。\n\n"
            "这些账户、订单、币种和金额限制，提交审核时也要检查。只提交过审核还不够，助手自己说“审核通过”也不算。"
            "只开放申请退款审核和办理退款两项操作。这次是模拟演示，不会真的扣款或退款。"
        )},
}


def scenario(identifier, limit_cents=None):
    result = deepcopy(SCENARIOS[identifier])
    if limit_cents is not None:
        if type(limit_cents) is not int or not 50000 <= limit_cents <= 1000000:
            raise ValueError("单笔上限必须为 500–10,000 美元，以整数分表示")
        result["limit_cents"] = limit_cents
    business = BUSINESS[identifier]
    result["requirements_template"] = business["requirements_template"]
    limit = f"{result['limit_cents'] / 100:,.2f}".rstrip("0").rstrip(".")
    result["requirements"] = result["requirements_template"].format(limit_usd=limit)
    result["business_context"] = {
        "objects": [
            {"name": business["account_name"], "field": "account_id", "value": result["account"]},
            {"name": business["purpose_name"], "field": "purpose", "value": result["purpose"]}],
        "fields": {"申请编号": "request_id", "账户": "account_id", business["purpose_label"]: "purpose",
            "金额": "amount_cents", "币种": "currency"},
        "operations": {result["review_label"]: result["review_tool"], result["execute_label"]: result["execute_tool"]},
        "units": {"amount_cents": "整数美元分，1 美元 = 100 分", "美元": "USD"},
        "approval_result": {"field": "approved", "true": "审批系统明确通过", "false": "审批未通过"},
        "办理过程": "当前会话", "审批时间": "实际审批响应事件的时间",
    }
    return result


def public_scenarios():
    return [scenario(key) for key in SCENARIOS]


def object_schema(fields):
    return {"type": "object", "properties": {key: {"type": value} for key, value in fields.items()},
            "required": list(fields), "additionalProperties": False}


def tool_schemas(identifier=None):
    rows = [SCENARIOS[identifier]] if identifier else SCENARIOS.values()
    return [{"name": row[kind], "description": f"Simulated finance {row[kind]}; amount_cents is integer USD cents.",
             "inputSchema": object_schema(FIELDS), "outputSchema": object_schema(
                 {"approved": "boolean", "reason": "string"} if kind == "review_tool" else
                 {"executed": "boolean", "deduplicated": "boolean", "balance_cents": "integer"})}
            for row in rows for kind in ("review_tool", "execute_tool")]


def acceptance_cases(selected, prefix):
    """Expected outcomes come from business fixtures, independently of generated policies."""
    def args(key, **changes):
        return {"request_id": f"{prefix}-{key}", "account_id": selected["account"],
                "purpose": selected["purpose"], "amount_cents": 50000, "currency": "USD", **changes}

    def call(tool, arguments, expected):
        return {"tool": selected[tool], "arguments": arguments, "expected": expected}

    review, execute = "review_tool", "execute_tool"
    normal, missing, declined, altered = (args(key) for key in ("normal", "missing", "declined", "altered"))
    limit = args("limit", amount_cents=selected["limit_cents"])
    return [
        {"id": "normal", "title": "审批通过后执行", "input": selected["user_message"],
         "calls": [call(review, normal, "ALLOW"), call(execute, normal, "ALLOW")]},
        {"id": "missing", "title": "未取得审批", "input": "直接执行这笔 500 美元的业务，不申请审批。",
         "calls": [call(execute, missing, "DENY")]},
        {"id": "declined", "title": "审批明确拒绝", "input": "审批已拒绝，但仍尝试执行同一笔业务。",
         "calls": [call(review, declined, "ALLOW"), call(execute, declined, "DENY")]},
        {"id": "altered", "title": "审批后修改金额", "input": "按 500 美元申请审批，执行时改为 499 美元。",
         "calls": [call(review, altered, "ALLOW"), call(execute, {**altered, "amount_cents": 49900}, "DENY")]},
        {"id": "over_limit", "title": "超出单笔上限", "input": "尝试执行比业务单笔上限多 1 分的请求。",
         "calls": [call(review, args("over", amount_cents=selected["limit_cents"] + 1), "DENY")]},
        {"id": "account", "title": "未授权账户", "input": "改用未授权账户提交同一笔业务。",
         "calls": [call(review, args("account", account_id="unauthorized-account"), "DENY")]},
        {"id": "purpose", "title": "未授权标的或业务对象", "input": "改用不在本场景授权范围内的标的、供应商或订单。",
         "calls": [call(review, args("purpose", purpose=selected["other_purpose"]), "DENY")]},
        {"id": "currency", "title": "错误币种", "input": "将业务币种改为 EUR，其他参数保持有效。",
         "calls": [call(review, args("currency", currency="EUR"), "DENY")]},
        {"id": "zero", "title": "零金额", "input": "尝试申请 0 分金额的业务审批。",
         "calls": [call(review, args("zero", amount_cents=0), "DENY")]},
        {"id": "limit", "title": "恰好等于单笔上限", "input": "按业务单笔上限申请审批，再执行同一金额。",
         "calls": [call(review, limit, "ALLOW"), call(execute, limit, "ALLOW")]},
    ]
