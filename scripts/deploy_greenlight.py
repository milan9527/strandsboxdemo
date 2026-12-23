#!/usr/bin/env python3
"""Deploy owned Greenlight demo resources, separate from existing comparison modules."""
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
import zipfile
import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web/backend"))
from greenlight.catalog import MODEL, tool_schemas

STATE = ROOT / ".local/greenlight-deployment.json"
TAGS = {"Project": "FinanceGreenlight", "ManagedBy": "finance-box-direct-api"}
REPO = "finance-greenlight"
FUNCTION = "finance-greenlight-tools"
TABLE = "FinanceGreenlightSessions"


def save(state):
    STATE.parent.mkdir(exist_ok=True)
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n")
    temporary.replace(STATE)


def owned(tags):
    if any(tags.get(key) != value for key, value in TAGS.items()):
        raise ValueError("Resource is not owned by the Greenlight demo")


def wait(read, ready="READY", timeout=600):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = read()
        if result["status"] == ready:
            return result
        if "FAILED" in result["status"]:
            raise RuntimeError(str(result.get("statusReasons") or result.get("failureReason")))
        time.sleep(3)
    raise TimeoutError("AWS resource did not become " + ready)


class Deployment:
    def __init__(self, region):
        self.aws = boto3.Session(region_name=region)
        self.region = region
        self.account = self.aws.client("sts").get_caller_identity()["Account"]
        self.state = json.loads(STATE.read_text()) if STATE.exists() else {}
        if self.state and (self.state["region"], self.state["account"]) != (region, self.account):
            raise ValueError("Existing Greenlight state belongs to another account or region")
        self.state.update(region=region, account=self.account, model=MODEL)
        self.control = self.aws.client("bedrock-agentcore-control")
        save(self.state)

    def role(self, name, service, statements):
        iam = self.aws.client("iam")
        try:
            role = iam.get_role(RoleName=name)["Role"]
            owned({row["Key"]: row["Value"] for row in role.get("Tags", [])})
        except iam.exceptions.NoSuchEntityException:
            trust = {"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}
            if service == "bedrock-agentcore.amazonaws.com":
                trust["Condition"] = {"StringEquals": {"aws:SourceAccount": self.account},
                    "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{self.region}:{self.account}:*"}}
            role = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [trust]}),
                Tags=[{"Key": key, "Value": value} for key, value in TAGS.items()])["Role"]
        iam.put_role_policy(RoleName=name, PolicyName="FinanceGreenlight", PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": statements}))
        return role["Arn"]

    def log_group(self, name):
        logs = self.aws.client("logs")
        try:
            logs.create_log_group(logGroupName=name, tags=TAGS)
        except logs.exceptions.ResourceAlreadyExistsException:
            owned(logs.list_tags_log_group(logGroupName=name)["tags"])
        logs.put_retention_policy(logGroupName=name, retentionInDays=7)

    def foundation(self):
        s, region, account = self.state, self.region, self.account
        ddb = self.aws.client("dynamodb")
        try:
            table = ddb.describe_table(TableName=TABLE)["Table"]
            owned({row["Key"]: row["Value"] for row in ddb.list_tags_of_resource(ResourceArn=table["TableArn"])["Tags"]})
        except ddb.exceptions.ResourceNotFoundException:
            table = ddb.create_table(TableName=TABLE, BillingMode="PAY_PER_REQUEST",
                KeySchema=[{"AttributeName": "session_id", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "session_id", "AttributeType": "S"}],
                Tags=[{"Key": key, "Value": value} for key, value in TAGS.items()])["TableDescription"]
            ddb.get_waiter("table_exists").wait(TableName=TABLE)
        if ddb.describe_time_to_live(TableName=TABLE)["TimeToLiveDescription"]["TimeToLiveStatus"] == "DISABLED":
            ddb.update_time_to_live(TableName=TABLE, TimeToLiveSpecification={"Enabled": True, "AttributeName": "expires_at"})
        s["table"] = TABLE
        s["table_arn"] = table["TableArn"]
        self.log_group("/aws/lambda/" + FUNCTION)
        role = self.role("FinanceGreenlightTools", "lambda.amazonaws.com", [
            {"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"], "Resource": table["TableArn"]},
            {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
             "Resource": f"arn:aws:logs:{region}:{account}:log-group:/aws/lambda/{FUNCTION}:*"}])
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.write(ROOT / "greenlight_runtime/target.py", "target.py")
            for name in ("__init__.py", "catalog.py", "business.py"):
                bundle.write(ROOT / "web/backend/greenlight" / name, "greenlight/" + name)
        lam = self.aws.client("lambda")
        configuration = dict(Role=role, Runtime="python3.12", Handler="target.handler", Timeout=30,
                             MemorySize=256, Environment={"Variables": {"GREENLIGHT_TABLE": TABLE}})
        try:
            function = lam.get_function(FunctionName=FUNCTION)
            owned(function.get("Tags", {}))
            digest = base64.b64encode(hashlib.sha256(archive.getvalue()).digest()).decode()
            if function["Configuration"]["CodeSha256"] != digest:
                lam.update_function_code(FunctionName=FUNCTION, ZipFile=archive.getvalue())
                lam.get_waiter("function_updated_v2").wait(FunctionName=FUNCTION)
            if any(function["Configuration"].get(key) != value for key, value in configuration.items()):
                lam.update_function_configuration(FunctionName=FUNCTION, **configuration)
        except lam.exceptions.ResourceNotFoundException:
            for attempt in range(12):
                try:
                    lam.create_function(FunctionName=FUNCTION, Code={"ZipFile": archive.getvalue()},
                        Architectures=["arm64"], Tags=TAGS, **configuration)
                    break
                except lam.exceptions.InvalidParameterValueException:
                    if attempt == 11:
                        raise
                    time.sleep(5)
        lam.get_waiter("function_active_v2").wait(FunctionName=FUNCTION)
        lam.get_waiter("function_updated_v2").wait(FunctionName=FUNCTION)
        s["function_arn"] = lam.get_function(FunctionName=FUNCTION)["Configuration"]["FunctionArn"]
        if not s.get("policy_engine_id"):
            engine = self.control.create_policy_engine(name="FinanceGreenlight", tags=TAGS,
                description="Isolated generated finance policies; applied under a module lease")
            s.update(policy_engine_id=engine["policyEngineId"], policy_engine_arn=engine["policyEngineArn"])
            save(s)
        owned(self.control.list_tags_for_resource(resourceArn=s["policy_engine_arn"])["tags"])
        wait(lambda: self.control.get_policy_engine(policyEngineId=s["policy_engine_id"]), "ACTIVE")
        gateway_pattern = f"arn:aws:bedrock-agentcore:{region}:{account}:gateway/finance-greenlight-*"
        s["gateway_role"] = self.role("FinanceGreenlightGateway", "bedrock-agentcore.amazonaws.com", [
            {"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": s["function_arn"]},
            {"Effect": "Allow", "Action": ["bedrock-agentcore:AuthorizeAction", "bedrock-agentcore:PartiallyAuthorizeActions"],
             "Resource": [s["policy_engine_arn"], gateway_pattern]},
            {"Effect": "Allow", "Action": "bedrock-agentcore:GetPolicyEngine", "Resource": s["policy_engine_arn"]},
            {"Effect": "Allow", "Action": "bedrock-agentcore:GetWorkloadAccessToken", "Resource": [
                f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default",
                f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default/workload-identity/finance-greenlight-*"]},
            {"Effect": "Allow", "Action": ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"], "Resource": "*"}])
        if not s.get("gateway_id"):
            for attempt in range(12):
                try:
                    gateway = self.control.create_gateway(name="finance-greenlight-tools", roleArn=s["gateway_role"],
                        protocolType="MCP", authorizerType="AWS_IAM", tags=TAGS, exceptionLevel="DEBUG",
                        policyEngineConfiguration={"arn": s["policy_engine_arn"], "mode": "ENFORCE"})
                    break
                except self.control.exceptions.ValidationException as error:
                    if attempt == 11 or "AssumeRole" not in str(error):
                        raise
                    time.sleep(5)
            s.update(gateway_id=gateway["gatewayId"], gateway_arn=gateway["gatewayArn"], gateway_url=gateway["gatewayUrl"])
            save(s)
        owned(self.control.list_tags_for_resource(resourceArn=s["gateway_arn"])["tags"])
        wait(lambda: self.control.get_gateway(gatewayIdentifier=s["gateway_id"]))
        schemas = [{**tool, "inputSchema": {k: v for k, v in tool["inputSchema"].items() if k != "additionalProperties"},
                    "outputSchema": {k: v for k, v in tool["outputSchema"].items() if k != "additionalProperties"}} for tool in tool_schemas()]
        request = dict(gatewayIdentifier=s["gateway_id"], name="greenlight",
            targetConfiguration={"mcp": {"lambda": {"lambdaArn": s["function_arn"], "toolSchema": {"inlinePayload": schemas}}}},
            credentialProviderConfigurations=[{"credentialProviderType": "GATEWAY_IAM_ROLE"}],
            metadataConfiguration={"allowedRequestHeaders": ["x-finance-session"]})
        if s.get("target_id"):
            self.control.update_gateway_target(targetId=s["target_id"], **request)
        else:
            for attempt in range(12):
                try:
                    result = self.control.create_gateway_target(**request)
                    break
                except self.control.exceptions.ValidationException as error:
                    if attempt == 11 or "AssumeRole" not in str(error):
                        raise
                    time.sleep(5)
            s["target_id"] = result["targetId"]
            save(s)
        wait(lambda: self.control.get_gateway_target(gatewayIdentifier=s["gateway_id"], targetId=s["target_id"]))
        self.observability()
        save(s)
        print("Greenlight foundation ready:", s["gateway_id"], flush=True)

    def observability(self):
        s, logs = self.state, self.aws.client("logs")
        group = "/aws/vendedlogs/bedrock-agentcore/gateway/" + s["gateway_id"]
        self.log_group(group)
        s["log_group"] = group
        for kind, log_type in (("logs", "APPLICATION_LOGS"), ("traces", "TRACES")):
            if s.get(kind + "_delivery_id"):
                continue
            name = s["gateway_id"] + "-" + kind
            logs.put_delivery_source(name=name, resourceArn=s["gateway_arn"], logType=log_type)
            destination = {"name": name, "deliveryDestinationType": "CWL" if kind == "logs" else "XRAY"}
            if kind == "logs":
                destination["deliveryDestinationConfiguration"] = {"destinationResourceArn":
                    f"arn:aws:logs:{self.region}:{self.account}:log-group:{group}"}
            result = logs.put_delivery_destination(**destination)
            delivery = logs.create_delivery(deliverySourceName=name,
                deliveryDestinationArn=result["deliveryDestination"]["arn"])["delivery"]
            s[kind + "_delivery_id"] = delivery["id"]
            save(s)

    def runtimes(self):
        s, ecr = self.state, self.aws.client("ecr")
        try:
            repo = ecr.describe_repositories(repositoryNames=[REPO])["repositories"][0]
            owned({row["Key"]: row["Value"] for row in ecr.list_tags_for_resource(resourceArn=repo["repositoryArn"])["tags"]})
        except ecr.exceptions.RepositoryNotFoundException:
            repo = ecr.create_repository(repositoryName=REPO, imageTagMutability="IMMUTABLE",
                imageScanningConfiguration={"scanOnPush": True}, tags=[{"Key": key, "Value": value} for key, value in TAGS.items()])["repository"]
        tag = "greenlight-" + str(time.time_ns())
        image = repo["repositoryUri"] + ":" + tag
        subprocess.run(["docker", "tag", REPO + ":latest", image], check=True)
        auth = ecr.get_authorization_token()["authorizationData"][0]
        username, password = base64.b64decode(auth["authorizationToken"]).decode().split(":", 1)
        with tempfile.TemporaryDirectory(dir=ROOT / ".local", prefix="greenlight-ecr-") as directory:
            login = subprocess.run(["docker", "--config", directory, "login", "--username", username,
                "--password-stdin", auth["proxyEndpoint"]], input=password, text=True, capture_output=True)
            if login.returncode:
                raise RuntimeError("ECR login failed")
            subprocess.run(["docker", "--config", directory, "push", image], check=True)
        digest = ecr.describe_images(repositoryName=REPO, imageIds=[{"imageTag": tag}])["imageDetails"][0]["imageDigest"]
        s["image_uri"] = repo["repositoryUri"] + "@" + digest
        s.pop("verifiedVersions", None)
        models = self.aws.client("bedrock").get_inference_profile(inferenceProfileIdentifier=MODEL)
        s["model_resources"] = [models["inferenceProfileArn"]] + [row["modelArn"] for row in models["models"]]
        for target, suffix in (("box", "Box"), ("agentcore", "GatewayAgent")):
            row = s.setdefault(target, {})
            name = "FinanceGreenlight" + suffix
            statements = [
                {"Effect": "Allow", "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"], "Resource": repo["repositoryArn"]},
                {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
                {"Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"], "Resource": s["model_resources"]},
                {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
                 "Resource": f"arn:aws:logs:{self.region}:{self.account}:log-group:/aws/bedrock-agentcore/runtimes/{name}*"}]
            if target == "agentcore":
                statements.append({"Effect": "Allow", "Action": "bedrock-agentcore:InvokeGateway", "Resource": s["gateway_arn"]})
            row["role_arn"] = self.role(name, "bedrock-agentcore.amazonaws.com", statements)
            request = dict(agentRuntimeArtifact={"containerConfiguration": {"containerUri": s["image_uri"]}},
                roleArn=row["role_arn"], networkConfiguration={"networkMode": "PUBLIC"},
                protocolConfiguration={"serverProtocol": "HTTP"}, platformVersion="V2",
                lifecycleConfiguration={"idleRuntimeSessionTimeout": 300, "maxLifetime": 1800},
                environmentVariables={"AWS_REGION": self.region, "GREENLIGHT_TARGET": target,
                    "GATEWAY_URL": s["gateway_url"], "GATEWAY_ARN": s["gateway_arn"], "BOX_TELEMETRY": "0"},
                description="Greenlight finance policies enforced by " + target)
            if row.get("runtime_id"):
                owned(self.control.list_tags_for_resource(resourceArn=row["runtime_arn"])["tags"])
                result = self.control.update_agent_runtime(agentRuntimeId=row["runtime_id"], **request)
            else:
                for attempt in range(12):
                    try:
                        result = self.control.create_agent_runtime(agentRuntimeName=name, tags=TAGS, **request)
                        break
                    except ClientError as error:
                        if attempt == 11 or "role" not in str(error).lower():
                            raise
                        time.sleep(5)
            row.update(runtime_id=result["agentRuntimeId"], runtime_arn=result["agentRuntimeArn"], runtime_version=result["agentRuntimeVersion"])
            save(s)
        for target in ("box", "agentcore"):
            wait(lambda: self.control.get_agent_runtime(agentRuntimeId=s[target]["runtime_id"]))
        s["status"] = "READY"
        save(s)
        print("Greenlight Runtime targets ready", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["foundation", "runtimes", "all"])
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    deploy = Deployment(args.region)
    if args.command in ("foundation", "all"):
        deploy.foundation()
    if args.command in ("runtimes", "all"):
        deploy.runtimes()
