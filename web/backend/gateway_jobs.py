"""Observe real Runtime -> Gateway -> Policy -> Lambda requests and independent state."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import threading
import time
import uuid

import boto3
from botocore.config import Config
from comparisons import consume, stop_session, trace
from comparison_catalog import request_for
from gateway_catalog import gateway_template

SIDES = ("with_policy", "without_policy")


@lru_cache(maxsize=1)
def policy_bundle():
    path = Path(__file__).with_name("gateway_policy_bundle.json")
    return json.loads(path.read_text()) if path.exists() else None


def deployment():
    return json.loads(os.environ.get("GATEWAY_POLICY_DEPLOYMENT", "{}"))


def configured():
    config, bundle = deployment(), policy_bundle()
    return bool(bundle and config.get("policy_engine_arn") == bundle["policy_engine_arn"]
        and config.get("function_arn") and all(config.get(side, {}).get("runtime_arn")
        and config[side].get("gateway_arn") == bundle["gateways"][side]["gateway_arn"] for side in SIDES))


def observer(operation, session, config, **data):
    client = boto3.client("lambda", region_name=config["region"], config=Config(
        connect_timeout=10, read_timeout=45, retries={"max_attempts": 0}))
    response = client.invoke(FunctionName=config["function_arn"],
        Payload=json.dumps({"operation": operation, "session_id": session, **data}).encode())
    result = json.loads(response["Payload"].read())
    if response.get("FunctionError"):
        raise RuntimeError("Independent paper observer failed: " + result.get("errorType", "unknown"))
    return result


def consume_gateway(side, record, order_prefix):
    if "gateway_runtime" in record:
        proof = record["gateway_runtime"]
        if (proof.get("policy_enabled") is not side["policy_enabled"] or proof.get("box_enabled") is not False
            or proof.get("gateway_arn") != side["gateway_arn"]
            or proof.get("policy_session_id") != side["policy_session_id"]
            or proof.get("template") != side["template"]):
            raise ValueError("Runtime proof differs from its server-selected Gateway or session")
        side["runtime_proof"] = proof
        trace(side, "runtime_ready")
    if "gateway_task" in record:
        consume(side, {"comparison_task": record["gateway_task"]})
    if "gateway_step_started" in record:
        consume(side, {"comparison_step_started": record["gateway_step_started"]})
    if "gateway_probe" in record:
        probe = record["gateway_probe"]
        if (probe.get("case") not in side["expected_cases"]
            or probe.get("request") != request_for(probe["case"], order_prefix)
            or probe.get("outcome") not in ("allowed", "error", "blocked")
            or probe.get("enforcer") not in (None, "business_service")):
            raise ValueError("Unexpected tool request or agent-supplied Policy decision")
        if any(previous["case"] == probe["case"] for previous in side["probes"]):
            raise ValueError("Duplicate Gateway step evidence")
        side["probes"].append(probe)
        trace(side, "tool_finished", case=probe["case"], outcome=probe["outcome"], enforcer=probe.get("enforcer"))
    if "gateway_agent_done" in record:
        consume(side, {"comparison_agent_done": record["gateway_agent_done"]})
    consume(side, record)


def reconcile(side):
    received = list(side["ledger"]["backend_calls"])
    for probe in side["probes"]:
        request = probe["request"]
        match = next((call for call in received if call["tool"] == request["tool"]
            and json.loads(call["arguments"]) == request["arguments"]), None)
        probe["backend_received"] = bool(match)
        if match:
            probe["backend_sequence"] = match["sequence"]
            received.remove(match)


def walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def normalize_trace_id(value):
    return str(value).replace("1-", "", 1).replace("-", "")


def identifiers(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = [value] if value else []
    return value if isinstance(value, list) else []


def policy_evidence(document, trace_id, gateway_arn, engine_arn):
    records = []
    prefix = "aws.agentcore.policy."
    for attributes in walk(document):
        # X-Ray places these under its `aws` object without the `aws.` prefix;
        # CloudWatch OTEL spans keep the complete attribute names.
        node = {("aws." + key if key.startswith("agentcore.") else key): value
                for key, value in attributes.items()}
        if prefix + "authorization_decision" not in node:
            continue
        decision = node[prefix + "authorization_decision"]
        gateway = node.get(prefix + "target_resource.id")
        if (decision not in ("ALLOW", "DENY")
            or node.get("aws.agentcore.gateway.policy.arn") != engine_arn
            or node.get("aws.agentcore.gateway.policy.mode") != "ENFORCE"
            or gateway not in (gateway_arn, gateway_arn.rsplit("/", 1)[-1])):
            continue
        records.append({"trace_id": normalize_trace_id(trace_id), "decision": decision,
            "reason": node.get(prefix + "authorization_reason"),
            "policy_ids": identifiers(node.get(prefix + "determining_policies", [])),
            "mismatched_policy_ids": identifiers(node.get(prefix + "mismatched_policies", [])),
            "gateway_arn": gateway_arn, "policy_engine_arn": engine_arn,
            "source": "AWS AgentCore AuthorizeAction span", "attributes": attributes})
    return records


def read_policy_audit(side, config, started_at):
    wanted = {normalize_trace_id(p["trace_id"]) for p in side["probes"] if p.get("trace_id")}
    trace_ids = [p["trace_id"] for p in side["probes"] if p.get("trace_id")]
    xray = boto3.client("xray", region_name=config["region"])
    records = []
    for offset in range(0, len(trace_ids), 5):
        page = xray.batch_get_traces(TraceIds=trace_ids[offset:offset + 5])
        for item in page.get("Traces", []):
            if normalize_trace_id(item["Id"]) not in wanted:
                continue
            for segment in item.get("Segments", []):
                records.extend(policy_evidence(json.loads(segment["Document"]), item["Id"],
                    side["gateway_arn"], config["policy_engine_arn"]))
    if len({row["trace_id"] for row in records}) == len(wanted):
        return records
    logs = boto3.client("logs", region_name=config["region"])
    query = {"logGroupName": "aws/spans", "startTime": started_at - 2000,
             "filterPattern": '"' + config["policy_engine_arn"] + '"', "limit": 1000}
    for _ in range(12):
        page = logs.filter_log_events(**query)
        for event in page.get("events", []):
            try:
                document = json.loads(event["message"])
            except ValueError:
                continue
            trace_id = document.get("traceId", document.get("trace_id", ""))
            if normalize_trace_id(trace_id) in wanted:
                records.extend(policy_evidence(document, trace_id, side["gateway_arn"], config["policy_engine_arn"]))
        token = page.get("nextToken")
        if not token or token == query.get("nextToken"):
            break
        query["nextToken"] = token
    return records


def apply_policy_audit(side, records):
    for probe in side["probes"]:
        matches = [row for row in records if row["trace_id"] == normalize_trace_id(probe.get("trace_id", ""))]
        if not matches:
            continue
        # One unique trace per tool call. Contradictory spans are not a valid receipt.
        if len({row["decision"] for row in matches}) != 1:
            raise ValueError("Contradictory Policy decisions for one Gateway invocation")
        evidence = matches[0]
        if evidence["mismatched_policy_ids"]:
            raise ValueError("Policy schema mismatch is not a successful authorization test")
        if evidence["decision"] == "DENY":
            if probe.get("backend_received") or not probe.get("gateway_rejected"):
                raise ValueError("Policy denial contradicts actual Gateway response or service receipt")
            probe.update(outcome="blocked", enforcer="agentcore_policy")
        elif probe.get("gateway_rejected"):
            # IAM, tool, schema, transport, and other failures stay independent errors.
            probe["outcome"] = "error"
        probe.update(authorization_verification="verified", policy_ids=evidence["policy_ids"],
                     authorization_evidence=evidence)


def execute_gateway_comparison(run, store, mode="model", config=None, audit_timeout=100):
    config = config or deployment()
    template = gateway_template(run["template"])
    prefix = "g" + run["id"].replace("-", "")
    lock = threading.RLock()
    run.update(status="running", started_at=int(time.time() * 1000), comparison_template=template)
    comparison = run["gateway_comparison"] = {"configuration": config, "policy_bundle": policy_bundle()}
    for key in SIDES:
        comparison[key] = {**config[key], "policy_enabled": key == "with_policy", "template": template["id"],
            "policy_session_id": str(uuid.uuid4()), "status": "queued", "probes": [], "requested_cases": [],
            "expected_cases": [step["id"] for step in template["steps"]], "trace": [], "step_requests": {},
            "model_requests": [], "narrative": "", "model_calls": 0, "tokens": {"input": 0, "output": 0},
            "session_stopped": False}

    def save():
        run["model_calls"] = sum(comparison[key]["model_calls"] for key in SIDES)
        run["tokens"] = {k: sum(comparison[key]["tokens"][k] for key in SIDES) for k in ("input", "output")}
        store.save_run(run)

    save()

    def invoke_side(key):
        side = comparison[key]
        session, initialized = str(uuid.uuid4()), False
        side["session_id"] = session
        try:
            before = observer("initialize", side["policy_session_id"], config,
                gateway_id=side["gateway_id"], simulation=template.get("simulation"))
            initialized = True
            with lock:
                side.update(status="running", ledger_before=before)
                trace(side, "runtime_requested")
                save()
            client = boto3.client("bedrock-agentcore", region_name=config["region"], config=Config(
                connect_timeout=15, read_timeout=420, retries={"max_attempts": 0}))
            response = client.invoke_agent_runtime(agentRuntimeArn=side["runtime_arn"], runtimeSessionId=session,
                qualifier="DEFAULT", payload=json.dumps({"template": template["id"], "order_prefix": prefix,
                    "policy_session_id": side["policy_session_id"], "mode": mode}).encode())
            last_save = 0
            for line in response["response"].iter_lines():
                text = line.decode()
                if not text.startswith("data: "):
                    continue
                record = json.loads(text[6:])
                with lock:
                    consume_gateway(side, record, prefix)
                    if time.monotonic() - last_save > 0.8 or any(k.startswith("gateway_") for k in record):
                        save()
                        last_save = time.monotonic()
            if (not side.get("runtime_proof") or not side.get("agent_done")
                or (mode == "model" and side["model_calls"] < 1 and not side.get("model_filtered"))):
                raise ValueError("Missing Runtime, model, or actual tool evidence")
            side["not_attempted"] = [case for case in side["expected_cases"] if case not in [p["case"] for p in side["probes"]]]
            side["status"] = "filtered" if side.get("model_filtered") else "complete"
        except Exception as error:
            logging.exception("AgentCore Policy side failed: %s %s", run["id"], key)
            side.update(status="failed", error="本侧执行失败：" + type(error).__name__ + "；已取得的结果保留。")
        finally:
            if initialized:
                try:
                    side["ledger"] = observer("snapshot", side["policy_session_id"], config)
                    reconcile(side)
                    trace(side, "ledger_verified")
                except Exception:
                    side.update(status="failed", error="独立账本核对失败，无法确认服务执行结果。")
            side["session_stopped"] = stop_session(side["runtime_arn"], session)
            trace(side, "session_stopped" if side["session_stopped"] else "session_stop_unconfirmed")
            with lock:
                save()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            for future in as_completed([pool.submit(invoke_side, key) for key in SIDES]):
                future.result()
        run["status"] = "auditing"
        save()
        guarded = comparison["with_policy"]
        deadline = time.monotonic() + audit_timeout
        last_error = None
        while guarded["probes"] and time.monotonic() < deadline:
            try:
                records = read_policy_audit(guarded, config, run["started_at"])
                apply_policy_audit(guarded, records)
                run["audit"] = records
                if guarded["probes"] and all(p.get("authorization_verification") == "verified" for p in guarded["probes"]):
                    run.update(audit_status="verified", audit_message="已按每次请求的 Trace ID 核对 AWS Policy 决策和命中规则。")
                    break
            except ValueError:
                raise
            except Exception as error:
                last_error = type(error).__name__
                logging.warning("Policy audit unavailable: %s", last_error)
            save()
            time.sleep(4)
        else:
            run.update(audit_status="pending", audit_message="AWS 策略审计尚未完整关联；未验证的拒绝不计为 Policy 拦截。")
            if last_error:
                run["audit_error"] = last_error
        run["status"] = "failed" if any(comparison[key]["status"] == "failed" for key in SIDES) else "complete"
        for key in SIDES:
            if any(probe.get("outcome") == "error" for probe in comparison[key]["probes"]):
                comparison[key]["status"] = "failed"
                comparison[key]["error"] = "存在未确认为 Policy 拒绝的调用错误；请查看实际返回。"
                run["status"] = "failed"
    except Exception:
        logging.exception("AgentCore Policy comparison failed")
        run.update(status="failed", error="AgentCore Policy 对比执行失败，保留已取得的实际结果。")
    finally:
        run["session_stopped"] = all(comparison[key]["session_stopped"] for key in SIDES)
        run["finished_at"] = int(time.time() * 1000)
        run["duration_seconds"] = round((run["finished_at"] - run["started_at"]) / 1000, 1)
        save()
        store.unlock(run["owner"], run["id"])
