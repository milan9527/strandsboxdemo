#!/usr/bin/env python3
"""Two identical Runtime images and one IAM role; only Box containment differs."""
import argparse
import base64
import json
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".local/comparison-deployment.json"
TAGS = {"Project": "FinanceBoxComparison", "ManagedBy": "finance-box-direct-api"}
NAMES = {"with_box": "FinanceBoxCompareGuarded", "without_box": "FinanceBoxCompareOpen"}
ROLE = "FinanceBoxComparisonRole"
REPO = "finance-box-comparison"
MODEL = "global.anthropic.claude-sonnet-5-5"
AUDIT = "/aws/bedrock-agentcore/runtimes/FinanceBoxCompare-box-audit"


def save(state):
    STATE.parent.mkdir(exist_ok=True)
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n")
    temporary.replace(STATE)


def owned(tags):
    if any(tags.get(key) != value for key, value in TAGS.items()):
        raise RuntimeError("Resource is not owned by this comparison deployment")


def deploy(region):
    aws = boto3.Session(region_name=region)
    account = aws.client("sts").get_caller_identity()["Account"]
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    if state and (state["account"] != account or state["region"] != region):
        raise RuntimeError("Deployment state belongs to another account/region")
    state.update(account=account, region=region, model=MODEL, auditLogGroup=AUDIT, auditLogStream="policy")
    mcp_file = ROOT / ".local/trading-mcp-deployment.json"
    mcp = json.loads(mcp_file.read_text()) if mcp_file.exists() else None
    if mcp:
        if mcp.get("verifiedVersion") != mcp.get("runtimeVersion") or (mcp["account"], mcp["region"]) != (account, region):
            raise RuntimeError("Verify the independent paper MCP Runtime before connecting agents")
        state["tradingMcp"] = {k: mcp[k] for k in ("runtimeArn", "runtimeId", "runtimeVersion", "imageUri")}
    state.pop("verifiedVersions", None)
    save(state)
    ecr, iam, control = aws.client("ecr"), aws.client("iam"), aws.client("bedrock-agentcore-control")
    try:
        repository = ecr.describe_repositories(repositoryNames=[REPO])["repositories"][0]
        owned({t["Key"]: t["Value"] for t in ecr.list_tags_for_resource(resourceArn=repository["repositoryArn"])["tags"]})
    except ecr.exceptions.RepositoryNotFoundException:
        repository = ecr.create_repository(repositoryName=REPO, imageTagMutability="IMMUTABLE",
            imageScanningConfiguration={"scanOnPush": True}, tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])["repository"]
    state.update(repositoryUri=repository["repositoryUri"])
    save(state)
    try:
        role = iam.get_role(RoleName=ROLE)["Role"]
        owned({t["Key"]: t["Value"] for t in role.get("Tags", [])})
    except iam.exceptions.NoSuchEntityException:
        role = iam.create_role(RoleName=ROLE, Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()],
            AssumeRolePolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [{
                "Effect": "Allow", "Principal": {"Service": "bedrock-agentcore.amazonaws.com"}, "Action": "sts:AssumeRole",
                "Condition": {"StringEquals": {"aws:SourceAccount": account},
                              "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{region}:{account}:*"}}}]}))["Role"]
    models = aws.client("bedrock").get_inference_profile(inferenceProfileIdentifier=MODEL)
    statements = [
        {"Effect": "Allow", "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"],
         "Resource": repository["repositoryArn"]},
        {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
        {"Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
         "Resource": [models["inferenceProfileArn"]] + [m["modelArn"] for m in models["models"]]},
        {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
         "Resource": f"arn:aws:logs:{region}:{account}:log-group:/aws/bedrock-agentcore/runtimes/FinanceBoxCompare*"},
    ]
    if mcp:
        statements.append({"Effect": "Allow", "Action": ["bedrock-agentcore:InvokeAgentRuntime", "bedrock-agentcore:StopRuntimeSession"],
                           "Resource": [mcp["runtimeArn"], mcp["runtimeArn"] + "/*"]})
    iam.put_role_policy(RoleName=ROLE, PolicyName="ComparisonRuntime",
                       PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": statements}))
    state["roleArn"] = role["Arn"]
    logs = aws.client("logs")
    try:
        logs.create_log_group(logGroupName=AUDIT, tags=TAGS)
    except logs.exceptions.ResourceAlreadyExistsException:
        owned(logs.list_tags_log_group(logGroupName=AUDIT)["tags"])
    logs.put_retention_policy(logGroupName=AUDIT, retentionInDays=7)
    try:
        logs.create_log_stream(logGroupName=AUDIT, logStreamName="policy")
    except logs.exceptions.ResourceAlreadyExistsException:
        pass
    tag = "comparison-" + str(time.time_ns())
    image = repository["repositoryUri"] + ":" + tag
    subprocess.run(["docker", "tag", REPO + ":latest", image], check=True)
    auth = ecr.get_authorization_token()["authorizationData"][0]
    username, password = base64.b64decode(auth["authorizationToken"]).decode().split(":", 1)
    with tempfile.TemporaryDirectory(prefix="comparison-ecr-") as directory:
        result = subprocess.run(["docker", "--config", directory, "login", "--username", username,
                                 "--password-stdin", auth["proxyEndpoint"]], input=password, text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError("ECR authentication failed")
        subprocess.run(["docker", "--config", directory, "push", image], check=True)
    digest = ecr.describe_images(repositoryName=REPO, imageIds=[{"imageTag": tag}])["imageDetails"][0]["imageDigest"]
    state["imageUri"] = repository["repositoryUri"] + "@" + digest
    save(state)
    for side, name in NAMES.items():
        prior = state.setdefault(side, {"clientToken": str(uuid.uuid4())})
        request = dict(agentRuntimeArtifact={"containerConfiguration": {"containerUri": state["imageUri"]}},
            roleArn=state["roleArn"], networkConfiguration={"networkMode": "PUBLIC"},
            protocolConfiguration={"serverProtocol": "HTTP"}, platformVersion="V2",
            lifecycleConfiguration={"idleRuntimeSessionTimeout": 300, "maxLifetime": 3600},
            environmentVariables={"COMPARE_BOX_ENABLED": str(side == "with_box").lower(),
                "COMPARE_RUNTIME_NAME": name, "BOX_TELEMETRY": "0", "PYTHONUNBUFFERED": "1", "AWS_REGION": region},
            description="Same real-model agent and tools; " + ("Box enabled" if side == "with_box" else "Box disabled"))
        if mcp:
            request["environmentVariables"]["TRADING_MCP_ARN"] = mcp["runtimeArn"]
        if prior.get("runtimeId"):
            owned(control.list_tags_for_resource(resourceArn=prior["runtimeArn"]).get("tags", {}))
            result = control.update_agent_runtime(agentRuntimeId=prior["runtimeId"],
                                                  metadataConfiguration={"requireMMDSV2": True}, **request)
        else:
            for attempt in range(8):
                try:
                    result = control.create_agent_runtime(agentRuntimeName=name, clientToken=prior["clientToken"],
                                                          tags=TAGS, **request)
                    break
                except ClientError as error:
                    message = str(error).lower()
                    if attempt == 7 or not ("role" in message and ("assum" in message or "propagat" in message)):
                        raise
                    time.sleep(5)
        prior.update(runtimeId=result["agentRuntimeId"], runtimeArn=result["agentRuntimeArn"],
                     runtimeVersion=result["agentRuntimeVersion"], runtimeName=name)
        save(state)
        print(side, prior["runtimeId"], flush=True)
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        statuses = {}
        for side in NAMES:
            detail = control.get_agent_runtime(agentRuntimeId=state[side]["runtimeId"])
            statuses[side] = detail["status"]
            if detail["status"].endswith("FAILED"):
                raise RuntimeError(detail.get("failureReason", detail["status"]))
        print(statuses, flush=True)
        if all(status == "READY" for status in statuses.values()):
            state["status"] = "READY"
            save(state)
            return
        time.sleep(10)
    raise TimeoutError("Comparison runtimes not ready; resource IDs saved")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", default="us-east-1")
    deploy(parser.parse_args().region)
