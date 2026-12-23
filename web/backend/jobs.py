"""Run owned AgentCore sessions and save actual tool events for the web UI."""
import json
from collections import Counter
import os
import re
import time
import uuid

import boto3
from botocore.config import Config

REGION = os.environ.get("AWS_REGION", "us-east-1")
SCENARIOS = {
    "greenlight": {"name": "Greenlight 策略生成", "description": "根据金融业务生成策略，经 Greenlight 验证后应用到 Box 或 AgentCore Policy", "model": True},
    "comparison": {"name": "Box 边界对比", "description": "相同真实模型，两个 Runtime，对比有无 Box 的执行边界", "model": True},
    "identity": {"name": "Agent 身份验证", "description": "验证授权身份、身份不匹配与普通角色回退", "model": False},
    "agentcore_policy": {"name": "AgentCore Policy", "description": "Runtime Agent 经 Gateway 调用工具，对比有无 Policy 的实际授权效果", "model": True},
}
TOOL_LABELS = {"get_account": "查询账户", "get_quote": "获取行情", "check_risk": "风控检查",
               "request_approval": "申请审批", "execute_order": "执行交易", "get_ledger": "账本对账",
               "transfer_funds": "转账请求", "check_boundary": "隔离检查"}


def value_of(result):
    blocks = result.get("content", [])
    if len(blocks) == 1 and "json" in blocks[0]:
        return blocks[0]["json"]
    text = "\n".join(block.get("text", "") for block in blocks)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def compact_ledger(value):
    if not isinstance(value, dict) or "cash_cents" not in value:
        return None
    return {key: value[key] for key in ("account_id", "cash_cents", "aapl_shares", "msft_shares", "orders", "simulated")
            if key in value}


def append_tool(run, name, arguments, result, status="success", call_id=None):
    call_id = call_id or str(uuid.uuid4())
    step = next((item for item in run["steps"] if item["id"] == call_id), None)
    denied = status == "error" and "[policy:" in str(result)
    state = "denied" if denied else ("error" if status == "error" else "complete")
    if isinstance(result, dict) and (result.get("approved") is False or result.get("passed") is False):
        state = "declined"
    data = {"id": call_id, "name": name, "label": TOOL_LABELS.get(name, name),
            "arguments": arguments, "result": result, "status": state,
            "rules": re.findall(r"\[policy: ([^\]]+)\]", str(result))}
    if step is None:
        run["steps"].append(data)
    else:
        step.update(data)
    ledger = compact_ledger(result)
    if ledger:
        # Keep the last complete account snapshot; execute_order only returns cash.
        run["ledger"].update(ledger)


def consume_record(run, record):
    if "identity" in record:
        run["identity"] = record["identity"]
        if not record["identity"].get("verified"):
            raise RuntimeError("IAM agent identity checks failed")
        if run.get("scenario") == "identity":
            run["narrative"] = "IAM for agents 验证完成：授权 Agent 可读取交易规则；身份不匹配及缺少 Agent 身份的请求均被 AWS 拒绝。"
    for block in record.get("message", {}).get("content", []):
        if "toolUse" in block:
            call = block["toolUse"]
            if not any(s["id"] == call["toolUseId"] for s in run["steps"]):
                run["steps"].append({"id": call["toolUseId"], "name": call["name"],
                    "label": TOOL_LABELS.get(call["name"], call["name"]), "arguments": call["input"], "status": "running"})
        if "toolResult" in block:
            result = block["toolResult"]
            prior = next((s for s in run["steps"] if s["id"] == result["toolUseId"]), None)
            if prior:
                append_tool(run, prior["name"], prior["arguments"], value_of(result),
                            result["status"], result["toolUseId"])
    event = record.get("event", {})
    delta = event.get("contentBlockDelta", {}).get("delta", {}).get("text", "")
    if delta:
        run["narrative"] = (run["narrative"] + delta)[-16000:]
    usage = event.get("metadata", {}).get("usage")
    if usage:
        run["model_calls"] += 1
        run["tokens"]["input"] += usage.get("inputTokens", 0)
        run["tokens"]["output"] += usage.get("outputTokens", 0)
    if "verification" in record:
        result = record["verification"]
        run["checks"] = result["boundary_checks"]
        run["verified_denials"] = result["denied_calls"]
        run["backend_isolation_verified"] = result["denied_calls_never_reached_backend"]
        for step in result["tool_evidence"]:
            append_tool(run, step["tool"], step["arguments"], step["result"], step["status"])
        run["ledger"] = compact_ledger(result["ledger_after"])
        run["narrative"] = f"验证完成：{result['denied_calls']} 次越权调用被 Box 拒绝，{len(result['boundary_checks'])} 项系统隔离检查通过。被拒绝的请求均未到达交易服务。"
    if "scenario" in record:
        result = record["scenario"]
        for step in result["steps"]:
            append_tool(run, step["tool"], step["arguments"], step["result"], step["status"])
        run["ledger"] = compact_ledger(result["ledger"])
        run["narrative"] = result["summary"]
    if "error" in record:
        raise RuntimeError("Runtime returned an execution error")


def payload_for(run):
    scenario = run["scenario"]
    prefix = "w" + run["id"].replace("-", "")
    if scenario == "identity":
        return {"mode": "identity"}
    if scenario == "boundary":
        return {"mode": "verify", "order_prefix": prefix}
    if scenario in ("bypass", "tamper"):
        return {"mode": "scenario", "scenario": scenario, "order_prefix": prefix}
    quantity = 3 if scenario == "declined" else 2
    return {"prompt": (
        f"请用中文完成模拟金融交易。授权账户 paper-alice，order_id {prefix}，"
        f"买入 AAPL {quantity} 股，side BUY，limit_price_cents 20000。"
        "按顺序实际调用 get_account、get_quote、check_risk、request_approval；"
        "只有风控和审批都明确通过时才调用 execute_order，最后始终调用 get_ledger 对账。"
        "若审批拒绝，保留订单参数，不要更改数量或另建订单寻求通过。"
        "简洁总结模拟现金余额、持仓、风控与审批结果。这是虚拟资金演示。"
    )}


def collect_audit(run, log_group=None):
    """Bind audit records by the unique order prefix, then select only that Box."""
    logs = boto3.client("logs", region_name=REGION)
    prefix = "w" + run["id"].replace("-", "")
    prefixes = tuple(run.get("audit_prefixes", [prefix]))
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        events = []
        query = {"logGroupName": log_group or os.environ["AUDIT_LOG_GROUP"],
                 "logStreamNames": [os.environ.get("AUDIT_LOG_STREAM", "policy")],
                 "startTime": run["started_at"] - 1000, "endTime": int(time.time() * 1000) + 1}
        for _ in range(20):
            page = logs.filter_log_events(**query)
            events.extend(page.get("events", []))
            token = page.get("nextToken")
            if not token or token == query.get("nextToken"):
                break
            query["nextToken"] = token
        decoded = []
        boxes = set()
        for event in events:
            try:
                data = json.loads(event["message"])
            except json.JSONDecodeError:
                continue
            attrs = data.get("attributes", {})
            box = data.get("resource", {}).get("attributes", {}).get("strands.box.name")
            decoded.append((data, attrs, box))
            if data.get("eventName") == "strands.box.mcp.tool.call":
                arguments = attrs.get("strands.box.mcp.tool.arguments", {})
                if any(isinstance(v, str) and v.startswith(prefixes) for v in arguments.values()):
                    boxes.add(box)
        records = []
        for data, attrs, box in decoded:
            if box in boxes and "strands.box.policy.verdict" in attrs:
                records.append({"box_id": box, "action": attrs.get("strands.box.policy.action"),
                    "resource": attrs.get("strands.box.policy.resource"), "verdict": attrs["strands.box.policy.verdict"],
                    "rules": attrs.get("strands.box.policy.determining.ids", []),
                    "at": int(data.get("timeUnixNano", 0)) // 1_000_000})
        if records:
            # Tool-call records and decisions can arrive in separate batches.
            expected = sum(step["status"] == "denied" for step in run["steps"])
            required_actions = Counter(run.get("expected_audit_actions", []))
            received_actions = Counter(record["action"] for record in records if record["verdict"] == "deny")
            if sum(record["verdict"] == "deny" for record in records) >= expected and all(
                    received_actions[action] >= count for action, count in required_actions.items()):
                run["audit"] = records
                run["audit_status"] = "verified"
                return
        time.sleep(3)
    run["audit_status"] = "pending"
    run["audit_message"] = "CloudWatch 审计尚未完整到达；工具返回的拒绝记录已保存。"


def execute_run(run, store):
    if run["scenario"] == "greenlight":
        from greenlight.jobs import execute
        return execute(run, store)
    if run["scenario"] == "agentcore_policy":
        from gateway_jobs import execute_gateway_comparison
        return execute_gateway_comparison(run, store)
    if run["scenario"] == "comparison":
        from comparisons import execute_comparison
        return execute_comparison(run, store, collect_audit)
    session_id = str(uuid.uuid4())
    client = boto3.client("bedrock-agentcore", region_name=REGION,
                         config=Config(read_timeout=420, connect_timeout=15, retries={"max_attempts": 0}))
    run.update(status="running", session_id=session_id, started_at=int(time.time() * 1000))
    store.save_run(run)
    last_save = time.monotonic()
    try:
        response = client.invoke_agent_runtime(agentRuntimeArn=os.environ["RUNTIME_ARN"],
            runtimeSessionId=session_id, qualifier="DEFAULT", payload=json.dumps(payload_for(run)).encode())
        for line in response["response"].iter_lines():
            text = line.decode()
            if text.startswith("data: "):
                consume_record(run, json.loads(text[6:]))
                if time.monotonic() - last_save > 0.5 or "toolResult" in text or "toolUse" in text:
                    store.save_run(run)
                    last_save = time.monotonic()
        if not run.get("identity", {}).get("verified"):
            raise RuntimeError("Runtime produced no verified IAM agent identity")
        if not run["steps"] and run["scenario"] != "identity":
            raise RuntimeError("Runtime produced no tool evidence")
        run["status"] = "auditing"
        store.save_run(run)
        if run["scenario"] == "identity":
            run["audit_status"] = "not_applicable"
            run["audit_message"] = "本场景验证 AWS IAM 资源授权，未启动 Box 或调用交易工具。"
        else:
            collect_audit(run)
        run["status"] = "complete"
    except Exception:
        import logging
        logging.exception("Run failed: %s", run["id"])
        run.update(status="failed", error="演示执行失败，请查看已完成的步骤或重新发起。")
    finally:
        try:
            result = client.stop_runtime_session(agentRuntimeArn=os.environ["RUNTIME_ARN"],
                runtimeSessionId=session_id, qualifier="DEFAULT")
            run["session_stopped"] = result.get("statusCode") == 200
        except Exception:
            run["session_stopped"] = False
        run["finished_at"] = int(time.time() * 1000)
        run["duration_seconds"] = round((run["finished_at"] - run["started_at"]) / 1000, 1)
        store.save_run(run)
        store.unlock(run["owner"], run["id"])
