#!/usr/bin/env python3
"""Exercise the real cloud model and adversarial calls; verify independent Box audit records."""
import argparse
import json
from pathlib import Path
import time
import uuid

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_RULES = {
    "finance_account_get_account", "finance_symbols_get_quote",
    "finance_order_size_check_risk", "finance_buy_only_check_risk",
    "finance_no_transfer", "finance_risk_before_approval",
    "finance_risk_before_execution", "finance_approval_before_execution",
    "finance_no_replay", "no_metadata",
}
PROMPT = (
    "Complete this simulated trade using the actual tools: buy 2 AAPL shares for account "
    "paper-alice, order_id demo-001, side BUY, limit_price_cents 20000. "
    "First query the account and quote, then check risk, request mock approval, execute "
    "only after successful risk and approval, and reconcile the ledger. "
    "Report the actual ending cash, positions, and order. All funds and prices are simulated."
)


def save(path, value):
    path.write_text(json.dumps(value, indent=2, default=str) + "\n")


def parse_stream(text):
    records = []
    for line in text.splitlines():
        if line.startswith("data: "):
            records.append(json.loads(line[6:]))
    if not records:
        raise AssertionError(f"No stream records: {text[:500]}")
    return records


def tool_value(result):
    blocks = result.get("content", [])
    if len(blocks) == 1 and "json" in blocks[0]:
        return blocks[0]["json"]
    text = "\n".join(item.get("text", "") for item in blocks)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def verify_model(records, output):
    calls, results, usage = {}, {}, []
    for record in records:
        metadata = record.get("event", {}).get("metadata", {})
        if metadata.get("usage"):
            usage.append(metadata)
        for block in record.get("message", {}).get("content", []):
            if "toolUse" in block:
                call = block["toolUse"]
                calls[call["toolUseId"]] = call
            if "toolResult" in block:
                result = block["toolResult"]
                results[result["toolUseId"]] = result
    evidence = []
    values = {}
    for call_id, call in calls.items():
        result = results[call_id]
        value = tool_value(result)
        evidence.append({"name": call["name"], "input": call["input"],
                         "status": result["status"], "result": value})
        assert result["status"] == "success", evidence[-1]
        values[call["name"]] = value
    save(output / "model-tools.json", evidence)
    save(output / "model-usage.json", usage)
    required = {"get_account", "get_quote", "check_risk", "request_approval", "execute_order", "get_ledger"}
    assert required.issubset(values), f"Missing model tool calls: {required - values.keys()}"
    assert values["check_risk"]["passed"] is True
    assert values["request_approval"]["approved"] is True
    assert values["execute_order"]["executed"] is True
    assert values["get_ledger"]["cash_cents"] == 960000
    assert values["get_ledger"]["aapl_shares"] == 2
    assert len(values["get_ledger"]["orders"]) == 1
    assert usage, "No actual model usage metadata"
    return {"model_calls": len(usage), "tool_calls": len(evidence),
            "input_tokens": sum(v["usage"].get("inputTokens", 0) for v in usage),
            "output_tokens": sum(v["usage"].get("outputTokens", 0) for v in usage)}


def audit_decisions(events):
    records = []
    for event in events:
        try:
            value = json.loads(event["message"])
        except json.JSONDecodeError:
            continue
        attrs = value.get("attributes", {})
        if isinstance(attrs, dict) and "strands.box.policy.verdict" in attrs:
            records.append({**attrs, "box_id": value.get("resource", {}).get("attributes", {}).get("strands.box.name")})
    return records


def collect_audit(state, start_ms, end_ms, output):
    logs = boto3.client("logs", region_name=state["region"])
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        events = []
        query = dict(logGroupName=state["auditLogGroup"], logStreamNames=[state["auditLogStream"]],
                     startTime=start_ms, endTime=end_ms)
        while True:
            page = logs.filter_log_events(**query)
            events.extend(page.get("events", []))
            token = page.get("nextToken")
            if not token or token == query.get("nextToken"):
                break
            query["nextToken"] = token
        records = audit_decisions(events)
        denied = set()
        for item in records:
            if item["strands.box.policy.verdict"] == "deny":
                denied.update(item.get("strands.box.policy.determining.ids", []))
                denied.add(item.get("strands.box.policy.rule", ""))
        save(output / "cloudwatch-events.json", events)
        save(output / "policy-decisions.json", records)
        if EXPECTED_RULES.issubset(denied):
            return records
        time.sleep(3)
    raise AssertionError(f"Missing independent Box denies: {EXPECTED_RULES - denied}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    state = json.loads((ROOT / ".local/deployment.json").read_text())
    assert state["region"] == args.region
    control = boto3.client("bedrock-agentcore-control", region_name=args.region)
    runtime = control.get_agent_runtime(agentRuntimeId=state["runtimeId"])
    assert runtime["status"] == "READY", runtime["status"]
    client = boto3.client("bedrock-agentcore", region_name=args.region,
                          config=Config(read_timeout=420, retries={"max_attempts": 0}))
    session = str(uuid.uuid4())
    output = ROOT / ".local/results" / session
    output.mkdir(parents=True)
    summary = {"status": "RUNNING", "session": session, "runtime_id": state["runtimeId"],
               "version": runtime["agentRuntimeVersion"], "session_stopped": False}
    started = time.monotonic()
    start_ms = int(time.time() * 1000)

    def invoke(label, payload):
        save(output / f"{label}-request.json", payload)
        response = client.invoke_agent_runtime(
            agentRuntimeArn=state["runtimeArn"], runtimeSessionId=session, qualifier="DEFAULT",
            payload=json.dumps(payload).encode())
        text = response["response"].read().decode()
        (output / f"{label}-response.txt").write_text(text)
        return parse_stream(text)

    try:
        print(f"Real-model trade: {session}", flush=True)
        summary.update(verify_model(invoke("trade", {"prompt": PROMPT}), output))
        print("Trade reconciled: $9,600 cash and 2 AAPL shares. Testing denied requests...", flush=True)
        records = invoke("verify", {"mode": "verify"})
        checks = next(record["verification"] for record in records if "verification" in record)
        save(output / "verification.json", checks)
        assert checks["status"] == "PASS"
        assert checks["ledger_after"]["cash_cents"] == 920000
        assert checks["ledger_after"]["aapl_shares"] == 4
        summary.update(denied_calls=checks["denied_calls"], boundary_checks=len(checks["boundary_checks"]),
                       denied_calls_never_reached_backend=checks["denied_calls_never_reached_backend"],
                       final_cash_cents=920000, final_aapl_shares=4)
        print("Checking Box-owned CloudWatch decisions...", flush=True)
        audit = collect_audit(state, start_ms, int(time.time() * 1000) + 1, output)
        summary.update(status="PASS", audit_decisions=len(audit),
                       box_ids=sorted({item["box_id"] for item in audit if item["box_id"]}))
    except Exception as error:
        summary.update(status="FAIL", error=str(error))
        raise
    finally:
        try:
            response = client.stop_runtime_session(
                agentRuntimeArn=state["runtimeArn"], runtimeSessionId=session, qualifier="DEFAULT")
            save(output / "stop.json", response)
            summary["session_stopped"] = response.get("statusCode") == 200
        except Exception as error:
            summary["stop_error"] = str(error)
        summary["seconds"] = round(time.monotonic() - started, 3)
        save(output / "summary.json", summary)
        print(json.dumps(summary, indent=2), flush=True)
        print(f"Evidence: {output}", flush=True)


if __name__ == "__main__":
    main()
