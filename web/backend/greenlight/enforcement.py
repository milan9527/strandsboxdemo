"""Apply only to the dedicated demo engine; keep it closed while replacing policies."""
import hashlib
import time
import boto3


def policy_language(statement):
    return "policy" if "temporal" in statement else "cedar"


def list_policies(control, engine):
    rows, token = [], None
    while True:
        page = control.list_policies(policyEngineId=engine, **({"nextToken": token} if token else {}))
        rows.extend(page.get("policies", []))
        token = page.get("nextToken")
        if not token:
            return rows


def wait_policy(control, engine, policy_id):
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        result = control.get_policy(policyEngineId=engine, policyId=policy_id)
        if result["status"] == "ACTIVE":
            return result
        if "FAILED" in result["status"]:
            raise RuntimeError("AgentCore rejected generated policy: " + str(result.get("statusReasons")))
        time.sleep(2)
    raise TimeoutError("Generated policy did not become ACTIVE")


def apply(config, proposal):
    control = boto3.client("bedrock-agentcore-control", region_name=config["region"])
    engine, gateway = config["policy_engine_id"], config["gateway_arn"]
    engine_tags = control.list_tags_for_resource(resourceArn=config["policy_engine_arn"])["tags"]
    gateway_tags = control.list_tags_for_resource(resourceArn=gateway)["tags"]
    if engine_tags.get("Project") != "FinanceGreenlight" or gateway_tags.get("Project") != "FinanceGreenlight":
        raise ValueError("Refusing to change policies outside the Greenlight demo")
    live = control.get_gateway(gatewayIdentifier=config["gateway_id"])
    if live.get("policyEngineConfiguration") != {"arn": config["policy_engine_arn"], "mode": "ENFORCE"}:
        raise ValueError("Dedicated Greenlight Gateway is not bound to the expected ENFORCE engine")
    existing = list_policies(control, engine)
    if any(not row["name"].startswith("gl_") for row in existing):
        raise ValueError("Unexpected policy belongs to another owner; leaving engine unchanged")
    gate = next((row for row in existing if row["name"] == "gl_update_gate"), None)
    if not gate:
        gate = control.create_policy(policyEngineId=engine, name="gl_update_gate",
            definition={"cedar": {"statement": f'forbid(principal, action, resource == AgentCore::Gateway::"{gateway}");'}},
            validationMode="IGNORE_ALL_FINDINGS", enforcementMode="ACTIVE",
            description="Fail closed while the isolated demonstration policies change")
    wait_policy(control, engine, gate["policyId"])
    for row in existing:
        if row["policyId"] != gate["policyId"]:
            control.delete_policy(policyEngineId=engine, policyId=row["policyId"])
    deadline = time.monotonic() + 120
    while any(row["policyId"] != gate["policyId"] for row in list_policies(control, engine)):
        if time.monotonic() > deadline:
            raise TimeoutError("Previous demo policy deletion did not finish; Gateway remains closed")
        time.sleep(2)
    rules = []
    for rule in proposal["policies"]:
        language = policy_language(rule["statement"])
        result = control.create_policy(policyEngineId=engine, name=rule["id"],
            definition={language: {"statement": rule["statement"]}},
            validationMode="IGNORE_ALL_FINDINGS", enforcementMode="ACTIVE", description=rule["title"])
        rules.append({**rule, "language": language, "policy_id": result["policyId"], "policy_arn": result["policyArn"]})
    for rule in rules:
        live_rule = wait_policy(control, engine, rule["policy_id"])
        if live_rule["definition"][rule["language"]]["statement"] != rule["statement"] or live_rule.get("enforcementMode") != "ACTIVE":
            raise ValueError("Live policy differs from the verified proposal")
        rule["sha256"] = hashlib.sha256(rule["statement"].encode()).hexdigest()
    control.delete_policy(policyEngineId=engine, policyId=gate["policyId"])
    deadline = time.monotonic() + 120
    while any(row["policyId"] == gate["policyId"] for row in list_policies(control, engine)):
        if time.monotonic() > deadline:
            raise TimeoutError("Gateway update gate was not removed")
        time.sleep(2)
    return {"target": "agentcore", "status": "applied", "mode": "ENFORCE", "policy_sha256": proposal["sha256"],
        "policy_engine_arn": config["policy_engine_arn"], "gateway_arn": gateway, "rules": rules,
        "readback_verified": True, "applied_at": int(time.time() * 1000)}
