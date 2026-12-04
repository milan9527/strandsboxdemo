#!/usr/bin/env python3
"""Deploy an IAM-protected, native MCP paper broker via direct AWS APIs."""
import base64
import json
from pathlib import Path
import subprocess
import tempfile
import time
import uuid
from urllib.parse import quote
import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / ".local/trading-mcp-deployment.json"
NAME = "FinanceBoxTradingMcp"
REPO = "finance-box-trading-mcp"
TAGS = {"Project": NAME, "ManagedBy": "finance-box-direct-api"}


def save(state):
    temporary = FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n")
    temporary.replace(FILE)


def owned(tags):
    if any(tags.get(k) != v for k, v in TAGS.items()):
        raise RuntimeError("Resource is not owned by the paper MCP deployment")


def main():
    region = "us-east-1"
    aws = boto3.Session(region_name=region)
    account = aws.client("sts").get_caller_identity()["Account"]
    state = json.loads(FILE.read_text()) if FILE.exists() else {"region": region, "account": account, "clientToken": str(uuid.uuid4())}
    if (state["region"], state["account"]) != (region, account):
        raise ValueError("Deployment state belongs to another account or region")
    save(state)
    ecr, iam, control = aws.client("ecr"), aws.client("iam"), aws.client("bedrock-agentcore-control")
    try:
        repository = ecr.describe_repositories(repositoryNames=[REPO])["repositories"][0]
        owned({t["Key"]: t["Value"] for t in ecr.list_tags_for_resource(resourceArn=repository["repositoryArn"])["tags"]})
    except ecr.exceptions.RepositoryNotFoundException:
        repository = ecr.create_repository(repositoryName=REPO, imageTagMutability="IMMUTABLE",
            imageScanningConfiguration={"scanOnPush": True}, tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])["repository"]
    try:
        role = iam.get_role(RoleName=NAME + "Role")["Role"]
        owned({t["Key"]: t["Value"] for t in role.get("Tags", [])})
    except iam.exceptions.NoSuchEntityException:
        role = iam.create_role(RoleName=NAME + "Role", Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()],
            AssumeRolePolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [{
                "Effect": "Allow", "Principal": {"Service": "bedrock-agentcore.amazonaws.com"}, "Action": "sts:AssumeRole",
                "Condition": {"StringEquals": {"aws:SourceAccount": account},
                              "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{region}:{account}:*"}}}]}))["Role"]
    iam.put_role_policy(RoleName=NAME + "Role", PolicyName="PaperMcpRuntime", PolicyDocument=json.dumps({
        "Version": "2012-10-17", "Statement": [
            {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
            {"Effect": "Allow", "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"],
             "Resource": repository["repositoryArn"]},
            {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
             "Resource": f"arn:aws:logs:{region}:{account}:log-group:/aws/bedrock-agentcore/runtimes/{NAME}*"}
        ]}))
    tag = "paper-" + str(time.time_ns())
    image = repository["repositoryUri"] + ":" + tag
    subprocess.run(["docker", "tag", REPO + ":latest", image], check=True)
    auth = ecr.get_authorization_token()["authorizationData"][0]
    user, password = base64.b64decode(auth["authorizationToken"]).decode().split(":", 1)
    with tempfile.TemporaryDirectory(prefix="paper-mcp-ecr-") as directory:
        login = subprocess.run(["docker", "--config", directory, "login", "--username", user, "--password-stdin",
                                auth["proxyEndpoint"]], input=password, text=True, capture_output=True)
        if login.returncode:
            raise RuntimeError("ECR authentication failed")
        subprocess.run(["docker", "--config", directory, "push", image], check=True)
    digest = ecr.describe_images(repositoryName=REPO, imageIds=[{"imageTag": tag}])["imageDetails"][0]["imageDigest"]
    state.update(imageUri=repository["repositoryUri"] + "@" + digest, roleArn=role["Arn"])
    save(state)
    request = dict(agentRuntimeArtifact={"containerConfiguration": {"containerUri": state["imageUri"]}},
        roleArn=role["Arn"], networkConfiguration={"networkMode": "PUBLIC"},
        protocolConfiguration={"serverProtocol": "MCP"}, platformVersion="V2",
        lifecycleConfiguration={"idleRuntimeSessionTimeout": 300, "maxLifetime": 3600},
        environmentVariables={"PYTHONUNBUFFERED": "1", "AWS_REGION": region},
        description="Independent virtual paper broker; agent authorization is enforced by Box, not this MCP service")
    if state.get("runtimeId"):
        owned(control.list_tags_for_resource(resourceArn=state["runtimeArn"]).get("tags", {}))
        result = control.update_agent_runtime(agentRuntimeId=state["runtimeId"],
                                              metadataConfiguration={"requireMMDSV2": True}, **request)
    else:
        for attempt in range(8):
            try:
                result = control.create_agent_runtime(agentRuntimeName=NAME, clientToken=state["clientToken"],
                                                      tags=TAGS, **request)
                break
            except ClientError as error:
                message = str(error).lower()
                if attempt == 7 or not ("role" in message and ("assum" in message or "propagat" in message)):
                    raise
                time.sleep(5)
    state.update(runtimeId=result["agentRuntimeId"], runtimeArn=result["agentRuntimeArn"],
                 runtimeVersion=result["agentRuntimeVersion"])
    state["url"] = f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{quote(state['runtimeArn'], safe='')}/invocations?qualifier=DEFAULT"
    save(state)
    for _ in range(90):
        detail = control.get_agent_runtime(agentRuntimeId=state["runtimeId"])
        print(state["runtimeId"], detail["status"], flush=True)
        if detail["status"] == "READY":
            state["status"] = "READY"
            save(state)
            return
        if detail["status"].endswith("FAILED"):
            raise RuntimeError(detail.get("failureReason", detail["status"]))
        time.sleep(10)
    raise TimeoutError("MCP Runtime not ready; deployment IDs saved")


if __name__ == "__main__":
    main()
