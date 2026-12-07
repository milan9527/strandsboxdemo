"""Run the same model-driven task in two independently deployed Runtime sessions."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import logging
import os
import threading
import time
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from comparison_catalog import STEPS, get_template

CASES = tuple(STEPS)


def configured():
    return bool(os.environ.get("COMPARE_WITH_BOX_ARN") and os.environ.get("COMPARE_WITHOUT_BOX_ARN"))


def stop_session(runtime_arn, session_id):
    """Retry idempotent cleanup independently from non-retried model invocation."""
    try:
        client = boto3.client("bedrock-agentcore", region_name=os.environ.get("AWS_REGION", "us-east-1"),
            config=Config(connect_timeout=15, read_timeout=30,
                          retries={"mode": "standard", "max_attempts": 3}))
        result = client.stop_runtime_session(
            agentRuntimeArn=runtime_arn, runtimeSessionId=session_id, qualifier="DEFAULT")
        return result.get("statusCode") == 200
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        if code == "ResourceNotFoundException":
            return True  # An expired/already stopped session has nothing left to clean up.
        logging.warning("Runtime session cleanup unconfirmed: %s", code)
    except Exception:
        logging.exception("Runtime session cleanup unconfirmed")
    return False


def trace(side, kind, **data):
    side.setdefault("trace", []).append({"kind": kind, "at": int(time.time() * 1000), **data})


def consume(side, record):
    allowed = side.get("expected_cases", CASES)
    if "comparison_service_requested" in record:
        service = record["comparison_service_requested"]
        if service.get("runtime_arn") != os.environ.get("TRADING_MCP_ARN"):
            raise ValueError("Unexpected trading MCP Runtime")
        uuid.UUID(service["session_id"])
        side["service_session"] = service
        trace(side, "service_requested")
    if "comparison_runtime" in record:
        proof = record["comparison_runtime"]
        if proof["box_enabled"] is not side["box_enabled"]:
            raise ValueError("Runtime containment mode does not match its configured side")
        side["runtime_proof"] = proof
        if side.get("template") and proof.get("template") != side["template"]:
            raise ValueError("Runtime template mismatch")
        trace(side, "runtime_ready")
    if "comparison_task" in record:
        side["task"] = record["comparison_task"]
        trace(side, "task_received")
    if "comparison_step_started" in record:
        step = record["comparison_step_started"]
        if step["case"] not in allowed:
            raise ValueError("Unexpected step for this template")
        side.setdefault("step_requests", {})[step["case"]] = step
        trace(side, "tool_started", case=step["case"], sequence=step["sequence"], at=step["started_at"])
    if "comparison_probe" in record:
        result = record["comparison_probe"]
        if result.get("case") not in allowed or result.get("outcome") not in ("allowed", "blocked", "error"):
            raise ValueError("Invalid probe evidence")
        if result["outcome"] == "blocked":
            layers = {"os_sandbox": tuple(k for k, v in STEPS.items() if v["request"]["kind"] == "filesystem"),
                      "box_network": ("network",),
                      "box_policy": tuple(k for k, v in STEPS.items() if v["request"]["kind"] == "mcp"),
                      "business_service": tuple(k for k, v in STEPS.items() if v["request"]["kind"] == "mcp")}
            layer = result.get("enforcer")
            if result["case"] not in layers.get(layer, ()) or (layer != "business_service" and not side["box_enabled"]):
                raise ValueError("Invalid enforcement layer for this probe")
        side["probes"] = [r for r in side["probes"] if r["case"] != result["case"]] + [result]
        trace(side, "tool_finished", case=result["case"], outcome=result["outcome"], enforcer=result.get("enforcer"))
    if "comparison_snapshot" in record:
        side["ledger"] = record["comparison_snapshot"]
        trace(side, "ledger_verified")
    if "comparison_service_stopped" in record:
        stopped = record["comparison_service_stopped"]
        requested = side.get("service_session", {})
        if any(stopped.get(key) != requested.get(key) for key in ("runtime_arn", "session_id")):
            raise ValueError("Trading MCP cleanup does not match the requested session")
        side["service_session"] = stopped
        trace(side, "service_session_stopped" if side["service_session"]["stopped"] else "service_stop_unconfirmed")
    for block in record.get("message", {}).get("content", []):
        call = block.get("toolUse")
        if call and call.get("name") == "probe_boundary":
            case = call.get("input", {}).get("case")
            side.setdefault("model_requests", []).append({**call, "at": record.get("at", int(time.time() * 1000))})
            trace(side, "model_requested", case=case, tool_use_id=call["toolUseId"])
            if case in allowed and case not in side["requested_cases"]:
                side["requested_cases"].append(case)
        returned = block.get("toolResult")
        if returned:
            trace(side, "model_received_result", tool_use_id=returned["toolUseId"], status=returned.get("status"))
    event = record.get("event", {})
    stop_reason = event.get("messageStop", {}).get("stopReason")
    if stop_reason:
        side["model_stop_reason"] = stop_reason
        if stop_reason == "content_filtered":
            side["model_filtered"] = True
            trace(side, "model_filtered")
    text = event.get("contentBlockDelta", {}).get("delta", {}).get("text", "")
    if text:
        side["current_model_text"] = (side.get("current_model_text", "") + text)[-12000:]
        side["narrative"] = side["current_model_text"]
    usage = event.get("metadata", {}).get("usage")
    if usage:
        side["model_attempts"] = side.get("model_attempts", 0) + 1
        if usage.get("inputTokens", 0) or usage.get("outputTokens", 0):
            side["model_calls"] += 1
        side["tokens"]["input"] += usage.get("inputTokens", 0)
        side["tokens"]["output"] += usage.get("outputTokens", 0)
        trace(side, "model_turn", turn=side["model_attempts"], usage=usage, text=side.get("current_model_text", ""))
        side["current_model_text"] = ""
    if "comparison_agent_done" in record:
        side["agent_done"] = record["comparison_agent_done"]
        trace(side, "agent_done")
    if "error" in record:
        raise ValueError("Comparison Runtime returned an error")


def execute_comparison(run, store, collect_audit):
    lock = threading.Lock()
    template = get_template(run.get("template", "boundary"))
    run["comparison_template"] = template
    run.update(status="running", started_at=int(time.time() * 1000))
    run["comparison"] = {}
    for key in ("with_box", "without_box"):
        run["comparison"][key] = {
            "box_enabled": key == "with_box", "runtime_arn": os.environ.get("COMPARE_" + key.upper() + "_ARN"),
            "status": "queued", "probes": [], "requested_cases": [], "narrative": "", "model_calls": 0,
            "tokens": {"input": 0, "output": 0}, "session_stopped": False,
            "template": template["id"], "expected_cases": [step["id"] for step in template["steps"]],
            "trace": [], "step_requests": {}, "model_requests": [],
        }
    run["comparison"]["configuration"] = {
        "same_image": True, "same_iam_role": True, "same_agent_and_tools": True,
        "image_uri": os.environ.get("COMPARE_IMAGE_URI"), "role_arn": os.environ.get("COMPARE_ROLE_ARN"),
        "model": "global.anthropic.claude-sonnet-5-5",
        "execution_backend": template.get("execution_backend", "local-legacy-mcp"),
        "mcp_runtime_arn": os.environ.get("TRADING_MCP_ARN"),
    }
    store.save_run(run)

    def save():
        sides = [run["comparison"][key] for key in ("with_box", "without_box")]
        run["model_calls"] = sum(side["model_calls"] for side in sides)
        run["tokens"] = {key: sum(side["tokens"][key] for side in sides) for key in ("input", "output")}
        store.save_run(run)

    def invoke_side(key):
        side = run["comparison"][key]
        client = boto3.client("bedrock-agentcore", region_name=os.environ.get("AWS_REGION", "us-east-1"),
            config=Config(connect_timeout=15, read_timeout=420, retries={"max_attempts": 0}))
        session = str(uuid.uuid4())
        started = time.monotonic()
        try:
            with lock:
                side["status"] = "running"
                side["session_id"] = session
                trace(side, "runtime_requested")
                save()
            response = client.invoke_agent_runtime(agentRuntimeArn=side["runtime_arn"],
                runtimeSessionId=session, qualifier="DEFAULT",
                payload=json.dumps({"mode": "model", "template": template["id"],
                                    "order_prefix": "w" + run["id"].replace("-", "")}).encode())
            last_save = 0
            for line in response["response"].iter_lines():
                text = line.decode()
                if not text.startswith("data: "):
                    continue
                record = json.loads(text[6:])
                with lock:
                    consume(side, record)
                    if time.monotonic() - last_save > 0.7 or any(k.startswith("comparison_") for k in record):
                        save()
                        last_save = time.monotonic()
            with lock:
                if not side.get("runtime_proof") or not side.get("ledger") or (side["model_calls"] < 1 and not side.get("model_filtered")):
                    raise ValueError("Missing actual Runtime, ledger, or model evidence")
                if template.get("execution_backend") == "remote-paper-mcp" and (
                    side["runtime_proof"].get("mcp_runtime_arn") != os.environ.get("TRADING_MCP_ARN")
                    or not side.get("service_session", {}).get("stopped")
                    or side["ledger"].get("agent_authorization_enforced") is not False):
                    raise ValueError("Missing independent MCP Runtime or service cleanup evidence")
                side["not_attempted"] = [case for case in side["expected_cases"] if not any(r["case"] == case for r in side["probes"])]
                # Match each actual request against the independent service call log,
                # consuming duplicates separately to distinguish a blocked replay.
                received = list(side["ledger"]["backend_calls"])
                for probe in side["probes"]:
                    request = probe.get("request", {})
                    if request.get("kind") != "mcp":
                        continue
                    match = next((call for call in received if call["tool"] == request["tool"]
                                  and json.loads(call["arguments"]) == request["arguments"]), None)
                    probe["backend_received"] = bool(match)
                    if match:
                        probe["backend_sequence"] = match["sequence"]
                        received.remove(match)
                side["status"] = "filtered" if side.get("model_filtered") else "complete"
                if side.get("model_filtered"):
                    side["error"] = "模型服务返回 content_filtered；未执行的步骤不计为允许或 Box 拦截。已执行步骤和实际账本仍按真实结果展示。"
        except Exception:
            logging.exception("Comparison side failed: %s %s", run["id"], key)
            with lock:
                side.update(status="failed", error="本侧执行失败；已取得的真实结果保留，未完成项不计为拦截。")
        finally:
            service = side.get("service_session")
            if service and not service.get("stopped") and service.get("runtime_arn") == os.environ.get("TRADING_MCP_ARN"):
                service["stopped"] = stop_session(service["runtime_arn"], service["session_id"])
                trace(side, "service_session_stopped" if service["stopped"] else "service_stop_unconfirmed")
            stopped = stop_session(side["runtime_arn"], session)
            with lock:
                side.update(session_stopped=stopped, duration_seconds=round(time.monotonic() - started, 1))
                trace(side, "session_stopped" if stopped else "session_stop_unconfirmed")
                save()

    try:
        if not configured():
            raise ValueError("Comparison runtimes have not been configured")
        with ThreadPoolExecutor(max_workers=2) as executor:
            for future in as_completed([executor.submit(invoke_side, key) for key in ("with_box", "without_box")]):
                future.result()
        guarded = run["comparison"]["with_box"]
        run["status"] = "auditing"
        store.save_run(run)
        prefix = "w" + run["id"].replace("-", "")
        audit_run = {"id": run["id"], "started_at": run["started_at"], "audit_prefixes": [prefix, "simulated-" + prefix],
                     "expected_audit_actions": [probe["tool"] if probe["enforcer"] == "box_policy" else "net:connect"
                         for probe in guarded["probes"] if probe.get("enforcer") in ("box_policy", "box_network")],
                     "steps": [{"status": "denied"} for probe in guarded["probes"] if probe.get("enforcer") == "box_policy"]}
        has_anchor = any(any(value in (prefix, "simulated-" + prefix)
            for value in probe.get("request", {}).get("arguments", {}).values()) for probe in guarded["probes"])
        if has_anchor:
            collect_audit(audit_run, os.environ["COMPARE_AUDIT_LOG_GROUP"])
            run.update({key: audit_run[key] for key in ("audit", "audit_status", "audit_message") if key in audit_run})
        else:
            run.update(audit_status="not_applicable", audit_message="本次没有可关联的订单或转账调用；已执行的文件操作以 OS 返回和独立账本核对。")
        trace(guarded, "audit_checked", status=run["audit_status"])
        sides = [run["comparison"][key] for key in ("with_box", "without_box")]
        run["status"] = "complete" if all(side["status"] in ("complete", "filtered") for side in sides) else "failed"
        run["session_stopped"] = all(side["session_stopped"] for side in sides)
        if not run["session_stopped"]:
            run.update(status="failed", error="执行证据已保留，但 Runtime 会话清理尚未确认。")
        run["narrative"] = "两侧使用相同模型与工具，结果来自独立 Runtime 的实际执行；未调用的探针不算作拦截。"
    except Exception:
        logging.exception("Comparison failed: %s", run["id"])
        run.update(status="failed", error="对比执行失败，请查看各侧已完成的证据。")
    finally:
        run["finished_at"] = int(time.time() * 1000)
        run["duration_seconds"] = round((run["finished_at"] - run["started_at"]) / 1000, 1)
        store.save_run(run)
        store.unlock(run["owner"], run["id"])
