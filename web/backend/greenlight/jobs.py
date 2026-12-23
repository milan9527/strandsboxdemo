"""Generate, prove, apply and observe one selected enforcement route."""
import json
import logging
import os
import time
import uuid
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from comparisons import stop_session
from gateway_jobs import observer, read_policy_audit, normalize_trace_id, walk
from . import author, enforcement, service
from .catalog import acceptance_cases, scenario
from .schema import schema_for, property_checks


def deployment():
    return json.loads(os.environ.get("GREENLIGHT_DEPLOYMENT", "{}"))


def configured():
    config = deployment()
    return bool(config.get("policy_engine_arn") and config.get("function_arn") and config.get("author", {}).get("runtime_arn")
        and all(config.get(t, {}).get("runtime_arn") for t in ("box", "agentcore")))


def lease(table, run_id, acquire=True):
    key = {"pk": "MODULE#GREENLIGHT", "sk": "POLICY_LOCK"}
    try:
        if acquire:
            table.put_item(Item={**key, "run_id": run_id, "expires_at": int(time.time()) + 3600},
                ConditionExpression="attribute_not_exists(pk) OR expires_at < :now",
                ExpressionAttributeValues={":now": int(time.time())})
        else:
            table.delete_item(Key=key, ConditionExpression="run_id = :id",
                ExpressionAttributeValues={":id": run_id})
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            if acquire:
                raise ValueError("另一任务正在使用 Greenlight 专用 Policy Engine，请稍后重新运行。") from error
        else:
            raise


def box_decisions(records):
    decisions = []
    for node in walk(records):
        if node.get("eventName") != "strands.box.policy.decision":
            continue
        attributes = {row["key"]: row["value"] for row in node["attributes"]}
        value = lambda key: attributes.get("strands.box.policy." + key, {}).get("stringValue")
        if value("category") != "greenlight":
            continue
        decisions.append({"decision": {"permit": "ALLOW", "deny": "DENY"}.get(value("verdict")),
            "tool": value("action"), "reason": value("reason"), "cause": value("cause"),
            "policy_ids": [row["stringValue"] for row in
                attributes.get("strands.box.policy.determining.ids", {}).get("arrayValue", {}).get("values", [])],
            "request_id": attributes.get("jsonrpc.request.id", {}).get("stringValue"),
            "timestamp": node["timeUnixNano"], "trace_id": node["traceId"],
            "source": "Strands Box policy decision audit", "attributes": attributes})
    return sorted(decisions, key=lambda row: int(row["timestamp"]))


def reconcile(probes, ledger):
    remaining = list(ledger["calls"])
    for probe in probes:
        request = probe["request"]
        match = next((row for row in remaining if row["tool"] == request["tool"]
            and row["arguments"] == request["arguments"]), None)
        probe["backend_received"] = match is not None
        if match:
            if probe["result"] != match["result"]:
                raise ValueError("Tool response differs from independent service receipt")
            probe["backend_receipt"] = match
            remaining.remove(match)
    if remaining:
        raise ValueError("Unexpected business calls outside the acceptance suite")


def verify_execution(data, selected, prefix):
    expected = [(f'{case["id"]}:{index}', request) for case in acceptance_cases(selected, prefix)
                for index, request in enumerate(case["calls"])]
    probes = data["probes"]
    if [(p["id"], p["request"]) for p in probes] != expected:
        raise ValueError("Actual tool calls differ from the independent acceptance suite")
    rules = data["application"]["rules"]
    known = {r.get("policy_id", r["id"]): r["id"] for r in rules}
    for probe in probes:
        evidence = probe.get("authorization_evidence")
        wanted = probe["request"]["expected"]
        if (not evidence or evidence["decision"] != wanted
            or evidence.get("mismatched_policy_ids")
            or ((wanted == "ALLOW" or data.get("target") == "box") and not evidence["policy_ids"])
            or "error" in str(evidence.get("reason", "")).lower()
            or "error" in str(evidence.get("cause", "")).lower()
            or any(rule not in known for rule in evidence["policy_ids"])
            or probe["rejected"] != (wanted == "DENY")
            or probe["backend_received"] != (wanted == "ALLOW")):
            raise ValueError("Policy decision, generated rule, response or independent receipt does not match: " + probe["id"])
        probe.update(verified=True, policy_ids=[known[r] for r in evidence["policy_ids"]],
                     default_deny=wanted == "DENY" and not evidence["policy_ids"],
                     outcome="denied" if wanted == "DENY" else "allowed")
    ledger = data["ledger"]
    if (len(ledger["calls"]) != 6 or len(ledger["transactions"]) != 2
        or ledger["balance_cents"] != 100000000 - 50000 - selected["limit_cents"]):
        raise ValueError("Independent ledger does not match the two approved transactions")
    data["summary"] = {"cases": 10, "tool_calls": len(probes), "denied": 8, "allowed": 6,
        "transactions": 2, "verified": True}


def execute(run, store, mode="model", config=None, audit_timeout=110):
    config = config or deployment()
    selected = scenario(run["template"], run.get("limit_cents"))
    target = run["target"]
    prefix, session = "gl" + uuid.uuid4().hex[:20], str(uuid.uuid4())
    policy_session = str(uuid.uuid4())
    runtime = config[target]["runtime_arn"]
    data = {"target": target, "scenario": selected, "phase": "generating", "attempts": [],
        "probes": [], "cases": acceptance_cases(selected, prefix), "gateway_arn": config["gateway_arn"],
        "runtime_arn": runtime, "runtime_version": config[target]["runtime_version"]}
    run.update(status="running", started_at=int(time.time() * 1000), greenlight=data,
        model_calls=0, tokens={"input": 0, "output": 0}, narrative="")
    locked = invoked = False
    save = lambda: store.save_run(run)
    save()
    try:
        schema = schema_for(selected, target)
        checks = property_checks(selected, target, config["gateway_arn"])
        feedback = None
        for attempt in range(2):
            data["phase"] = "generating"
            save()
            def generation_progress(value):
                data["generation_progress"] = value
                save()
            proposal = author.generate(selected, target, schema, config["gateway_arn"], config["region"], feedback,
                progress=generation_progress, config=config)
            data["proposal"] = proposal
            data["attempts"].append({"number": attempt + 1, "proposal": proposal})
            run["model_calls"] += proposal.get("model_calls", 1)
            for key in ("input", "output"):
                run["tokens"][key] += proposal["usage"].get(key + "Tokens", 0)
            data["phase"] = "verifying"
            save()
            def progress(report):
                data["verification"] = report
                save()
            try:
                report = service.verify(proposal["policies"], schema, checks, target, config["region"], progress)
                data["attempts"][-1]["verification"] = report
                if report["verified"]:
                    break
                feedback = json.dumps([r for r in report["properties"] if r["status"] != "verified"])
            except ClientError as error:
                if error.response["Error"]["Code"] != "ValidationException":
                    raise
                feedback = error.response["Error"]["Message"]
                data["attempts"][-1]["validation_error"] = feedback
            if attempt == 1:
                raise ValueError("生成策略未通过 Greenlight 验证，未应用。" + feedback[:1000])
        data["phase"] = "applying"
        save()
        if target == "agentcore":
            lease(store.table, run["id"])
            locked = True
            data["application"] = enforcement.apply(config, proposal)
            observer("initialize", policy_session, config, scenario=selected["id"],
                limit_cents=selected["limit_cents"], prefix=prefix, gateway_id=config["gateway_id"])
        else:
            data["application"] = {"target": "box", "status": "loading", "policy_sha256": proposal["sha256"],
                "rules": proposal["policies"]}
        save()
        client = boto3.client("bedrock-agentcore", region_name=config["region"], config=Config(
            connect_timeout=15, read_timeout=480, retries={"max_attempts": 0}))
        invoked = True
        response = client.invoke_agent_runtime(agentRuntimeArn=runtime, runtimeSessionId=session, qualifier="DEFAULT",
            payload=json.dumps({"target": target, "scenario": selected["id"], "limit_cents": selected["limit_cents"],
                "prefix": prefix, "policy_session_id": policy_session, "mode": mode,
                "policies": proposal["policies"], "policy_sha256": proposal["sha256"]}).encode())
        last_save = 0
        for line in response["response"].iter_lines():
            if not line.startswith(b"data: "):
                continue
            record = json.loads(line[6:])
            if "error" in record:
                raise RuntimeError(record["error"])
            if "greenlight_runtime" in record:
                proof = record["greenlight_runtime"]
                if (proof["target"] != target or proof["policy_sha256"] != proposal["sha256"]
                    or proof["box_enabled"] != (target == "box")
                    or (target == "agentcore" and proof["gateway_arn"] != config["gateway_arn"])
                    or (target == "box" and proof["policy_ids"] != [r["id"] for r in proposal["policies"]])):
                    raise ValueError("Runtime loaded another target or policy version")
                data["application"].update(status="applied", runtime_proof=proof, readback_verified=True)
                data["phase"] = "executing"
            if "greenlight_task" in record:
                data["task"] = record["greenlight_task"]
            if "greenlight_step_started" in record:
                data["active_step"] = record["greenlight_step_started"]
            if "greenlight_probe" in record:
                data["probes"].append(record["greenlight_probe"])
            if "greenlight_agent_done" in record:
                data["agent_done"] = record["greenlight_agent_done"]
            if "greenlight_snapshot" in record:
                data["ledger"] = record["greenlight_snapshot"]
            if "greenlight_box_audit" in record:
                data["audit"] = box_decisions(record["greenlight_box_audit"])
            event = record.get("event", {})
            run["narrative"] += event.get("contentBlockDelta", {}).get("delta", {}).get("text", "")
            usage = event.get("metadata", {}).get("usage")
            if usage:
                run["model_calls"] += 1
                for key in ("input", "output"):
                    run["tokens"][key] += usage.get(key + "Tokens", 0)
            if time.monotonic() - last_save > 1 or any(k.startswith("greenlight_") for k in record):
                save()
                last_save = time.monotonic()
        if not data.get("agent_done") or not data["application"].get("runtime_proof"):
            raise ValueError("Runtime did not provide complete execution evidence")
        if mode == "model" and run["model_calls"] <= len(data["attempts"]):
            raise ValueError("Missing actual acceptance-agent model invocation")
        run["status"], data["phase"] = "auditing", "auditing"
        save()
        if target == "agentcore":
            data["ledger"] = observer("snapshot", policy_session, config)
            deadline = time.monotonic() + audit_timeout
            while time.monotonic() < deadline:
                records = read_policy_audit(data, config, run["started_at"])
                for probe in data["probes"]:
                    matches = [r for r in records if r["trace_id"] == normalize_trace_id(probe.get("trace_id", ""))]
                    if matches:
                        if len({r["decision"] for r in matches}) != 1:
                            raise ValueError("Contradictory AWS authorization evidence")
                        probe["authorization_evidence"] = matches[0]
                if all(p.get("authorization_evidence") for p in data["probes"]):
                    break
                save()
                time.sleep(4)
        else:
            records = data.get("audit", [])
            if len(records) != len(data["probes"]) or len({r["request_id"] for r in records}) != len(records):
                raise ValueError("Incomplete or ambiguous Box authorization audit")
            for probe, evidence in zip(data["probes"], records):
                if evidence["tool"] != probe["request"]["tool"]:
                    raise ValueError("Box audit differs from serialized MCP invocation order")
                probe["authorization_evidence"] = evidence
        reconcile(data["probes"], data["ledger"])
        verify_execution(data, selected, prefix)
        data["phase"] = "complete"
        run.update(status="complete", audit_status="verified")
    except Exception as error:
        logging.exception("Greenlight workflow failed: %s", run["id"])
        run.update(status="failed", error=f"{type(error).__name__}: {str(error)[:1800]}")
        data["failed_phase"] = data["phase"]
        data["phase"] = "failed"
    finally:
        run["session_stopped"] = stop_session(runtime, session) if invoked else True
        if locked and run["session_stopped"]:
            lease(store.table, run["id"], acquire=False)
        run["finished_at"] = int(time.time() * 1000)
        save()
        store.unlock(run["owner"], run["id"])
