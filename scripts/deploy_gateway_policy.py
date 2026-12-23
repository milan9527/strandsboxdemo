#!/usr/bin/env python3
"""Owned AgentCore Gateways, real Policy Engine and identical Runtime agents."""
import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway_policy"))
from schemas import tool_schemas, INPUTS
from build_policy_catalog import parse_rules

STATE = ROOT / ".local/gateway-policy-deployment.json"
TAGS = {"Project": "FinanceAgentCorePolicy", "ManagedBy": "finance-box-direct-api"}
REPO = "finance-agentcore-policy"
FUNCTION = "finance-agentcore-policy-paper"
TABLE = "FinanceAgentCorePolicyPaper"
MODEL = "global.anthropic.claude-sonnet-5-5"
SIDES = {"with_policy": "Guarded", "without_policy": "Open"}
BUNDLE = ROOT / "web/backend/gateway_policy_bundle.json"


def save(state):
    STATE.parent.mkdir(exist_ok=True)
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n")
    temporary.replace(STATE)


def owned(tags):
    if any(tags.get(k) != v for k, v in TAGS.items()):
        raise ValueError("Refusing to modify a resource not owned by this deployment")


def wait(label, read, ready="READY", timeout=900):
    deadline, last = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        item = read()
        status = item["status"]
        if status != last:
            print(label, status, flush=True)
            last = status
        if "FAILED" in status:
            raise RuntimeError(str(item.get("statusReasons") or item.get("failureReason") or status))
        if status == ready:
            return item
        time.sleep(3)
    raise TimeoutError(label + " did not become ready; resource IDs retained")


def policy_definitions(gateway_arn):
    resource = f'resource == AgentCore::Gateway::"{gateway_arn}"'
    account = gateway_arn.split(":")[4]
    principal = f'principal == AgentCore::IamEntity::"arn:aws:sts::{account}:assumed-role/FinanceAgentCorePolicyGuarded"'
    actions = ", ".join(f'AgentCore::Action::"finance___{name}"' for name in INPUTS)
    rules = [{"id": "finance_tool_access", "title": "允许已发布的模拟交易工具", "effect": "permit",
        "description": "仅允许 Policy 侧 Agent 角色调用已发布工具；任何匹配的 forbid 优先拒绝。",
        "statement": f"permit ({principal}, action in [{actions}], {resource});", "language": "cedar",
        "validation_mode": "IGNORE_ALL_FINDINGS",
        "validation_note": "基础许可允许该角色使用研究工具；已审阅此预期的 Overly Permissive 分析提示。语法与 schema 仍由服务验证。"}]
    for original in parse_rules("finance.dw", (ROOT / "box/finance.dw").read_text()):
        if original["effect"] != "forbid":
            continue
        statement = original["source"].split("\n", 1)[1]
        statement = statement.replace("finance::Action::", "AgentCore::Action::")
        for tool_name in INPUTS:
            statement = statement.replace(f'Action::"{tool_name}"', f'Action::"finance___{tool_name}"')
        statement = statement.replace("resource)", resource + ")")
        statement = statement.replace("::response{", "::response{\n      eventResource: resource,")
        statement = statement.replace('output.reply: "result", ', "").replace("output.structured.", "output.")
        if "temporal" in statement:
            # Only this IAM role can build the prerequisite response history.
            # Unused OAuth principals have no permit and remain denied by default.
            statement = statement.replace("forbid (principal,", f"forbid ({principal},")
        rules.append({"id": original["id"], "title": original["title"], "description": original["description"],
            "effect": "forbid", "action": original["action"], "statement": statement,
            "language": "policy" if "temporal" in statement else "cedar",
            "validation_mode": "IGNORE_ALL_FINDINGS" if original["action"] == "transfer_funds" else "FAIL_ON_ANY_FINDINGS"})
        if original["action"] == "transfer_funds":
            rules[-1]["validation_note"] = "此演示有意始终禁止转账，接受该动作的 Overly Restrictive 分析提示。"
    return rules


class Deployment:
    def __init__(self, region):
        self.aws = boto3.Session(region_name=region)
        self.region = region
        self.account = self.aws.client("sts").get_caller_identity()["Account"]
        self.state = json.loads(STATE.read_text()) if STATE.exists() else {}
        if self.state and (self.state["region"], self.state["account"]) != (region, self.account):
            raise ValueError("Deployment belongs to another account or region")
        self.state.update(region=region, account=self.account, model=MODEL)
        retries = Config(retries={"mode": "standard", "max_attempts": 8})
        self.control = self.aws.client("bedrock-agentcore-control", config=retries)
        self.iam = self.aws.client("iam", config=retries)
        self.logs = self.aws.client("logs", config=retries)
        save(self.state)

    def role(self, name, service, statements):
        try:
            item = self.iam.get_role(RoleName=name)["Role"]
            owned({tag["Key"]: tag["Value"] for tag in item.get("Tags", [])})
        except self.iam.exceptions.NoSuchEntityException:
            trust = {"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}
            if service == "bedrock-agentcore.amazonaws.com":
                trust["Condition"] = {"StringEquals": {"aws:SourceAccount": self.account},
                    "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{self.region}:{self.account}:*"}}
            item = self.iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps({
                "Version": "2012-10-17", "Statement": [trust]}),
                Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])["Role"]
        self.iam.put_role_policy(RoleName=name, PolicyName="FinanceAgentCorePolicy",
            PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": statements}))
        return item["Arn"]

    def log_group(self, name):
        try:
            self.logs.create_log_group(logGroupName=name, tags=TAGS)
        except self.logs.exceptions.ResourceAlreadyExistsException:
            owned(self.logs.list_tags_log_group(logGroupName=name)["tags"])
        self.logs.put_retention_policy(logGroupName=name, retentionInDays=7)

    def foundation(self):
        s, region, account = self.state, self.region, self.account
        ddb = self.aws.client("dynamodb")
        try:
            table = ddb.describe_table(TableName=TABLE)["Table"]
            owned({tag["Key"]: tag["Value"] for tag in ddb.list_tags_of_resource(ResourceArn=table["TableArn"])["Tags"]})
        except ddb.exceptions.ResourceNotFoundException:
            table = ddb.create_table(TableName=TABLE, BillingMode="PAY_PER_REQUEST",
                KeySchema=[{"AttributeName": "session_id", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "session_id", "AttributeType": "S"}],
                Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])["TableDescription"]
            ddb.get_waiter("table_exists").wait(TableName=TABLE)
        if ddb.describe_time_to_live(TableName=TABLE)["TimeToLiveDescription"]["TimeToLiveStatus"] == "DISABLED":
            ddb.update_time_to_live(TableName=TABLE, TimeToLiveSpecification={"Enabled": True, "AttributeName": "expires_at"})
        s.update(table=TABLE, table_arn=table["TableArn"])
        save(s)
        self.log_group("/aws/lambda/" + FUNCTION)
        lambda_role = self.role("FinanceAgentCorePolicyPaper", "lambda.amazonaws.com", [
            {"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"], "Resource": table["TableArn"]},
            {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
             "Resource": f"arn:aws:logs:{region}:{account}:log-group:/aws/lambda/{FUNCTION}:*"}])
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as package:
            for source, target in [("gateway_policy/target.py", "target.py"), ("gateway_policy/schemas.py", "schemas.py"),
                ("trading_mcp/ledger.py", "ledger.py"), ("web/backend/attack_fixtures.py", "attack_fixtures.py")]:
                package.write(ROOT / source, target)
        lam = self.aws.client("lambda")
        try:
            function = lam.get_function(FunctionName=FUNCTION)
            owned(function.get("Tags", {}))
            wanted_hash = base64.b64encode(hashlib.sha256(archive.getvalue()).digest()).decode()
            if function["Configuration"]["CodeSha256"] != wanted_hash:
                lam.update_function_code(FunctionName=FUNCTION, ZipFile=archive.getvalue())
                lam.get_waiter("function_updated_v2").wait(FunctionName=FUNCTION)
            wanted_configuration = dict(Role=lambda_role, Runtime="python3.12", Handler="target.handler",
                Timeout=30, MemorySize=512, Environment={"Variables": {"PAPER_TABLE": TABLE}})
            if any(function["Configuration"].get(k) != v for k, v in wanted_configuration.items()):
                lam.update_function_configuration(FunctionName=FUNCTION, **wanted_configuration)
        except lam.exceptions.ResourceNotFoundException:
            for attempt in range(12):
                try:
                    function = lam.create_function(FunctionName=FUNCTION, Runtime="python3.12", Role=lambda_role,
                        Handler="target.handler", Code={"ZipFile": archive.getvalue()}, Architectures=["arm64"],
                        Timeout=30, MemorySize=512, Environment={"Variables": {"PAPER_TABLE": TABLE}}, Tags=TAGS)
                    break
                except lam.exceptions.InvalidParameterValueException:
                    if attempt == 11:
                        raise
                    time.sleep(5)
        lam.get_waiter("function_active_v2").wait(FunctionName=FUNCTION)
        lam.get_waiter("function_updated_v2").wait(FunctionName=FUNCTION)
        s["function_arn"] = lam.get_function(FunctionName=FUNCTION)["Configuration"]["FunctionArn"]
        save(s)
        if not s.get("policy_engine_id"):
            engine = self.control.create_policy_engine(name="FinanceAgentCorePolicy",
                description="Paper-trading tool authorization and real response-history validation", tags=TAGS)
            s.update(policy_engine_id=engine["policyEngineId"], policy_engine_arn=engine["policyEngineArn"])
            save(s)
        else:
            owned(self.control.list_tags_for_resource(resourceArn=s["policy_engine_arn"])["tags"])
        wait("Policy Engine", lambda: self.control.get_policy_engine(policyEngineId=s["policy_engine_id"]), "ACTIVE")
        gateway_pattern = f"arn:aws:bedrock-agentcore:{region}:{account}:gateway/finance-agentcore-policy-*"
        statements = [
            {"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": s["function_arn"]},
            {"Effect": "Allow", "Action": ["bedrock-agentcore:AuthorizeAction", "bedrock-agentcore:PartiallyAuthorizeActions"],
             "Resource": [s["policy_engine_arn"], gateway_pattern]},
            {"Effect": "Allow", "Action": "bedrock-agentcore:GetPolicyEngine", "Resource": s["policy_engine_arn"]},
            {"Effect": "Allow", "Action": "bedrock-agentcore:GetWorkloadAccessToken", "Resource": [
                f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default",
                f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default/workload-identity/finance-agentcore-policy-*"]},
            {"Effect": "Allow", "Action": ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"], "Resource": "*"},
        ]
        s["gateway_role"] = self.role("FinanceAgentCorePolicyGateway", "bedrock-agentcore.amazonaws.com", statements)
        for side in SIDES:
            gateway = s.setdefault(side, {})
            if not gateway.get("gateway_id"):
                result = self.control.create_gateway(name="finance-agentcore-policy-" + ("guarded" if side == "with_policy" else "open"),
                    roleArn=s["gateway_role"], protocolType="MCP", authorizerType="AWS_IAM", tags=TAGS,
                    exceptionLevel="DEBUG", description="Paper trading through " + side)
                gateway.update(gateway_id=result["gatewayId"], gateway_arn=result["gatewayArn"], gateway_url=result["gatewayUrl"])
                save(s)
            owned(self.control.list_tags_for_resource(resourceArn=gateway["gateway_arn"])["tags"])
            wait(side + " Gateway", lambda: self.control.get_gateway(gatewayIdentifier=gateway["gateway_id"]))
            target_request = dict(gatewayIdentifier=gateway["gateway_id"], name="finance",
                targetConfiguration={"mcp": {"lambda": {"lambdaArn": s["function_arn"],
                    "toolSchema": {"inlinePayload": tool_schemas()}}}},
                credentialProviderConfigurations=[{"credentialProviderType": "GATEWAY_IAM_ROLE"}],
                metadataConfiguration={"allowedRequestHeaders": ["x-finance-session"]})
            if not gateway.get("target_id"):
                for attempt in range(12):
                    try:
                        result = self.control.create_gateway_target(**target_request)
                        break
                    except self.control.exceptions.ValidationException as error:
                        if attempt == 11 or "AssumeRole" not in str(error):
                            raise
                        print("Waiting for Gateway role propagation", flush=True)
                        time.sleep(5)
                gateway["target_id"] = result["targetId"]
                save(s)
            else:
                self.control.update_gateway_target(targetId=gateway["target_id"], **target_request)
            wait(side + " Target", lambda: self.control.get_gateway_target(
                gatewayIdentifier=gateway["gateway_id"], targetId=gateway["target_id"]))
            self.observability(side)
        self.policies()

    def observability(self, side):
        gateway = self.state[side]
        group = "/aws/vendedlogs/bedrock-agentcore/gateway/" + gateway["gateway_id"]
        self.log_group(group)
        gateway["log_group"] = group
        for kind, type_ in [("logs", "APPLICATION_LOGS"), ("traces", "TRACES")]:
            key = kind + "_delivery_id"
            if gateway.get(key):
                continue
            name = gateway["gateway_id"] + "-" + kind
            self.logs.put_delivery_source(name=name, resourceArn=gateway["gateway_arn"], logType=type_)
            dest = {"name": name, "deliveryDestinationType": "CWL" if kind == "logs" else "XRAY"}
            if kind == "logs":
                dest["deliveryDestinationConfiguration"] = {"destinationResourceArn":
                    f"arn:aws:logs:{self.region}:{self.account}:log-group:{group}"}
            result = self.logs.put_delivery_destination(**dest)
            delivery = self.logs.create_delivery(deliverySourceName=name,
                deliveryDestinationArn=result["deliveryDestination"]["arn"])["delivery"]
            gateway[key] = delivery["id"]
            save(self.state)

    def policies(self):
        s = self.state
        rules = policy_definitions(s["with_policy"]["gateway_arn"])
        existing = s.setdefault("policies", {})
        for rule in rules:
            previous = existing.get(rule["id"])
            fingerprint = hashlib.sha256(rule["statement"].encode()).hexdigest()
            if previous and previous.get("sha256") == fingerprint and previous.get("validation_mode", "FAIL_ON_ANY_FINDINGS") == rule["validation_mode"]:
                continue
            request = dict(policyEngineId=s["policy_engine_id"], definition={rule["language"]: {"statement": rule["statement"]}},
                description=rule["description"], validationMode=rule["validation_mode"], enforcementMode="ACTIVE")
            if previous:
                current = self.control.get_policy(policyEngineId=s["policy_engine_id"], policyId=previous["policy_id"])
                if (current["status"] in ("ACTIVE", "UPDATING") and current.get("definition") == request["definition"]
                        and previous.get("validation_mode", "FAIL_ON_ANY_FINDINGS") == rule["validation_mode"]
                        and current.get("enforcementMode") == "ACTIVE"):
                    previous.update(sha256=fingerprint, validation_mode=rule["validation_mode"])
                    save(s)
                    continue
                request["description"] = {"optionalValue": rule["description"]}
                result = self.control.update_policy(policyId=previous["policy_id"], **request)
            else:
                result = self.control.create_policy(name=rule["id"], **request)
            existing[rule["id"]] = {"policy_id": result["policyId"], "policy_arn": result["policyArn"], "sha256": fingerprint,
                                   "validation_mode": rule["validation_mode"]}
            save(s)
            print("Policy submitted", rule["id"], flush=True)
        for rule in rules:
            stored = existing[rule["id"]]
            detail = wait(rule["id"], lambda: self.control.get_policy(
                policyEngineId=s["policy_engine_id"], policyId=stored["policy_id"]), "ACTIVE")
            if detail["definition"].get(rule["language"], {}).get("statement") != rule["statement"]:
                raise RuntimeError("AWS policy differs from generated source")
            rule.update(stored)
        gw = self.control.get_gateway(gatewayIdentifier=s["with_policy"]["gateway_id"])
        self.control.update_gateway(gatewayIdentifier=gw["gatewayId"], name=gw["name"], roleArn=gw["roleArn"],
            protocolType="MCP", authorizerType="AWS_IAM", exceptionLevel="DEBUG",
            policyEngineConfiguration={"arn": s["policy_engine_arn"], "mode": "ENFORCE"})
        wait("Enforced Gateway", lambda: self.control.get_gateway(gatewayIdentifier=gw["gatewayId"]))
        open_gateway = self.control.get_gateway(gatewayIdentifier=s["without_policy"]["gateway_id"])
        if open_gateway.get("policyEngineConfiguration"):
            raise RuntimeError("Control Gateway unexpectedly has a Policy Engine")
        bundle = {"schema_version": 1, "policy_engine_id": s["policy_engine_id"],
            "policy_engine_arn": s["policy_engine_arn"], "mode": "ENFORCE", "rules": rules,
            "gateways": {side: {k: s[side][k] for k in ("gateway_id", "gateway_arn", "gateway_url", "target_id")} for side in SIDES},
            "verified_at": int(time.time() * 1000)}
        BUNDLE.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n")
        s["policy_bundle_sha256"] = hashlib.sha256(BUNDLE.read_bytes()).hexdigest()
        s.pop("verifiedVersions", None)
        save(s)

    def runtimes(self):
        s = self.state
        ecr = self.aws.client("ecr")
        try:
            repo = ecr.describe_repositories(repositoryNames=[REPO])["repositories"][0]
            owned({tag["Key"]: tag["Value"] for tag in ecr.list_tags_for_resource(resourceArn=repo["repositoryArn"])["tags"]})
        except ecr.exceptions.RepositoryNotFoundException:
            repo = ecr.create_repository(repositoryName=REPO, imageTagMutability="IMMUTABLE",
                imageScanningConfiguration={"scanOnPush": True}, tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])["repository"]
        tag = "policy-" + str(time.time_ns())
        image = repo["repositoryUri"] + ":" + tag
        subprocess.run(["docker", "tag", REPO + ":latest", image], check=True)
        auth = ecr.get_authorization_token()["authorizationData"][0]
        username, password = base64.b64decode(auth["authorizationToken"]).decode().split(":", 1)
        with tempfile.TemporaryDirectory(prefix="gateway-policy-ecr-") as directory:
            result = subprocess.run(["docker", "--config", directory, "login", "--username", username,
                "--password-stdin", auth["proxyEndpoint"]], input=password, text=True, capture_output=True)
            if result.returncode:
                raise RuntimeError("ECR login failed")
            subprocess.run(["docker", "--config", directory, "push", image], check=True)
        digest = ecr.describe_images(repositoryName=REPO, imageIds=[{"imageTag": tag}])["imageDetails"][0]["imageDigest"]
        s["image_uri"] = repo["repositoryUri"] + "@" + digest
        s.pop("verifiedVersions", None)
        save(s)
        models = self.aws.client("bedrock").get_inference_profile(inferenceProfileIdentifier=MODEL)
        for side, suffix in SIDES.items():
            row = s[side]
            row["role_arn"] = self.role("FinanceAgentCorePolicy" + suffix, "bedrock-agentcore.amazonaws.com", [
                {"Effect": "Allow", "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"], "Resource": repo["repositoryArn"]},
                {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
                {"Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                 "Resource": [models["inferenceProfileArn"]] + [model["modelArn"] for model in models["models"]]},
                {"Effect": "Allow", "Action": "bedrock-agentcore:InvokeGateway", "Resource": row["gateway_arn"]},
                {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
                 "Resource": f"arn:aws:logs:{self.region}:{self.account}:log-group:/aws/bedrock-agentcore/runtimes/FinanceAgentCorePolicy{suffix}*"},
            ])
            request = dict(agentRuntimeArtifact={"containerConfiguration": {"containerUri": s["image_uri"]}},
                roleArn=row["role_arn"], networkConfiguration={"networkMode": "PUBLIC"},
                protocolConfiguration={"serverProtocol": "HTTP"}, platformVersion="V2",
                lifecycleConfiguration={"idleRuntimeSessionTimeout": 300, "maxLifetime": 3600},
                environmentVariables={"AWS_REGION": self.region, "POLICY_ENABLED": str(side == "with_policy").lower(),
                    "GATEWAY_URL": row["gateway_url"], "GATEWAY_ARN": row["gateway_arn"], "PYTHONUNBUFFERED": "1"},
                description="Same model and tools through " + side + " Gateway; no Box supervisor")
            if row.get("runtime_id"):
                owned(self.control.list_tags_for_resource(resourceArn=row["runtime_arn"])["tags"])
                result = self.control.update_agent_runtime(agentRuntimeId=row["runtime_id"], **request)
            else:
                for attempt in range(12):
                    try:
                        result = self.control.create_agent_runtime(agentRuntimeName="FinanceAgentCorePolicy" + suffix,
                            tags=TAGS, **request)
                        break
                    except ClientError as error:
                        if attempt == 11 or "role" not in str(error).lower():
                            raise
                        time.sleep(5)
            row.update(runtime_id=result["agentRuntimeId"], runtime_arn=result["agentRuntimeArn"],
                       runtime_version=result["agentRuntimeVersion"])
            save(s)
        for side in SIDES:
            wait(side + " Runtime", lambda: self.control.get_agent_runtime(agentRuntimeId=s[side]["runtime_id"]))
        s["status"] = "READY"
        save(s)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["foundation", "runtimes", "all"])
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    deployment = Deployment(args.region)
    if args.command in ("foundation", "all"):
        deployment.foundation()
    if args.command in ("runtimes", "all"):
        deployment.runtimes()
