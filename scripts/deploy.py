#!/usr/bin/env python3
"""Deploy the Box container with AWS APIs, without CDK or CloudFormation."""
import argparse
import base64
import datetime
import json
import pathlib
import subprocess
import tempfile
import time
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = pathlib.Path(__file__).resolve().parents[1]
STATE_FILE = ROOT / ".local/deployment.json"
PROJECT = "FinanceBoxDemo"
ROLE = "FinanceBoxDemoRuntimeRole"
REPOSITORY = "finance-box-demo"
TAGS = {"Project": PROJECT, "ManagedBy": "finance-box-direct-api"}
MODEL = "global.anthropic.claude-sonnet-5-5"
AUDIT_LOG_GROUP = f"/aws/bedrock-agentcore/runtimes/{PROJECT}-box-audit"
AUDIT_LOG_STREAM = "policy"


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, default=str) + "\n")
    temporary.replace(path)


def load_state():
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}


def check_tags(tags):
    if any(tags.get(key) != value for key, value in TAGS.items()):
        raise RuntimeError("Existing resource is not owned by this deployment; refusing to change it")


def clients(region):
    session = boto3.Session(region_name=region)
    configuration = Config(retries={"max_attempts": 5, "mode": "standard"})
    return {name: session.client(name, config=configuration) for name in
            ("sts", "iam", "ecr", "logs", "bedrock", "bedrock-agentcore-control")}


def plan(region):
    aws = clients(region)
    account = aws["sts"].get_caller_identity()["Account"]
    inference = aws["bedrock"].get_inference_profile(inferenceProfileIdentifier=MODEL)
    models = [inference["inferenceProfileArn"]] + [entry["modelArn"] for entry in inference["models"]]
    repository_arn = f"arn:aws:ecr:{region}:{account}:repository/{REPOSITORY}"
    trust = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
            "Action": "sts:AssumeRole",
            "Condition": {
                "StringEquals": {"aws:SourceAccount": account},
                "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{region}:{account}:*"},
            },
        }],
    }
    permissions = {
        "Version": "2012-10-17",
        "Statement": [
            {"Sid": "PullOwnImage", "Effect": "Allow",
             "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"],
             "Resource": repository_arn},
            {"Sid": "EcrAuthentication", "Effect": "Allow",
             "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
            {"Sid": "SelectedModelOnly", "Effect": "Allow",
             "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
             "Resource": models},
            {"Sid": "RuntimeLogs", "Effect": "Allow",
             "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
             "Resource": f"arn:aws:logs:{region}:{account}:log-group:/aws/bedrock-agentcore/runtimes/{PROJECT}-*"},
        ],
    }
    result = {
        "account": account, "region": region, "runtimeName": PROJECT,
        "repository": REPOSITORY, "roleName": ROLE, "model": MODEL,
        "platformVersion": "V2", "networkMode": "PUBLIC",
        "idleTimeoutSeconds": 300, "maxLifetimeSeconds": 3600,
        "trustPolicy": trust, "permissionsPolicy": permissions,
        "resources": ["ECR repository", "IAM execution role and inline policy", "AgentCore Runtime",
                      "Box audit CloudWatch log group and stream"],
        "traffic": "Agent -> Box policy/credential proxy -> permitted Bedrock endpoint; finance tools through Box MCP broker",
        "deploymentMechanism": "Direct boto3 API calls; no CloudFormation, CDK, Gateway, or Memory provisioning",
    }
    write_json(ROOT / ".local/deployment-plan.json", result)
    return aws, result


def provision(aws, desired, state):
    iam = aws["iam"]
    try:
        role = iam.get_role(RoleName=ROLE)["Role"]
        check_tags({entry["Key"]: entry["Value"] for entry in role.get("Tags", [])})
    except iam.exceptions.NoSuchEntityException:
        role = iam.create_role(
            RoleName=ROLE,
            AssumeRolePolicyDocument=json.dumps(desired["trustPolicy"]),
            Description="Execution role for Strands Box Runtime deployed via direct APIs",
            Tags=[{"Key": key, "Value": value} for key, value in TAGS.items()],
        )["Role"]
    state["roleArn"] = role["Arn"]
    write_json(STATE_FILE, state)
    iam.put_role_policy(
        RoleName=ROLE, PolicyName="FinanceBoxDemoRuntime",
        PolicyDocument=json.dumps(desired["permissionsPolicy"]),
    )
    ecr = aws["ecr"]
    try:
        repository = ecr.describe_repositories(repositoryNames=[REPOSITORY])["repositories"][0]
        check_tags({entry["Key"]: entry["Value"] for entry in
                    ecr.list_tags_for_resource(resourceArn=repository["repositoryArn"])["tags"]})
    except ecr.exceptions.RepositoryNotFoundException:
        repository = ecr.create_repository(
            repositoryName=REPOSITORY, imageTagMutability="IMMUTABLE",
            imageScanningConfiguration={"scanOnPush": True},
            tags=[{"Key": key, "Value": value} for key, value in TAGS.items()],
        )["repository"]
    state["repositoryUri"] = repository["repositoryUri"]
    state["repositoryArn"] = repository["repositoryArn"]
    write_json(STATE_FILE, state)
    logs = aws["logs"]
    try:
        logs.create_log_group(logGroupName=AUDIT_LOG_GROUP, tags=TAGS)
    except logs.exceptions.ResourceAlreadyExistsException:
        check_tags(logs.list_tags_log_group(logGroupName=AUDIT_LOG_GROUP)["tags"])
    logs.put_retention_policy(logGroupName=AUDIT_LOG_GROUP, retentionInDays=7)
    try:
        logs.create_log_stream(logGroupName=AUDIT_LOG_GROUP, logStreamName=AUDIT_LOG_STREAM)
    except logs.exceptions.ResourceAlreadyExistsException:
        pass
    state.update(auditLogGroup=AUDIT_LOG_GROUP, auditLogStream=AUDIT_LOG_STREAM)
    write_json(STATE_FILE, state)


def push_image(aws, state, local_image):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    tag = f"box-0.3.3-{stamp}-{uuid.uuid4().hex[:6]}"
    tagged = f'{state["repositoryUri"]}:{tag}'
    subprocess.run(["docker", "tag", local_image, tagged], check=True)
    auth = aws["ecr"].get_authorization_token()["authorizationData"][0]
    username, password = base64.b64decode(auth["authorizationToken"]).decode().split(":", 1)
    # The registry token goes only to docker's stdin and a private temporary config.
    with tempfile.TemporaryDirectory(prefix="finance-box-ecr-") as directory:
        login = subprocess.run(
            ["docker", "--config", directory, "login", "--username", username,
             "--password-stdin", auth["proxyEndpoint"]],
            input=password, text=True, capture_output=True,
        )
        if login.returncode:
            raise RuntimeError("ECR docker login failed")
        subprocess.run(["docker", "--config", directory, "push", tagged], check=True)
    image = aws["ecr"].describe_images(
        repositoryName=REPOSITORY, imageIds=[{"imageTag": tag}],
    )["imageDetails"][0]
    state["imageTag"] = tag
    state["imageUri"] = f'{state["repositoryUri"]}@{image["imageDigest"]}'
    write_json(STATE_FILE, state)


def create_runtime(aws, desired, state):
    control = aws["bedrock-agentcore-control"]
    request = {
        "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": state["imageUri"]}},
        "roleArn": state["roleArn"],
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "protocolConfiguration": {"serverProtocol": "HTTP"},
        "lifecycleConfiguration": {"idleRuntimeSessionTimeout": 300, "maxLifetime": 3600},
        "environmentVariables": {
            "BOX_TELEMETRY": "0",
            "PYTHONUNBUFFERED": "1",
        },
        "platformVersion": "V2",
        "description": "Simulated finance agent and Box 0.3.3; direct API deployment",
    }
    if state.get("runtimeId"):
        owned = control.list_tags_for_resource(resourceArn=state["runtimeArn"]).get("tags", {})
        check_tags(owned)
        response = control.update_agent_runtime(
            agentRuntimeId=state["runtimeId"],
            metadataConfiguration={"requireMMDSV2": True}, **request,
        )
    else:
        # IAM propagation can briefly delay a newly created execution role.
        for attempt in range(8):
            try:
                response = control.create_agent_runtime(
                    agentRuntimeName=PROJECT, clientToken=state["clientToken"],
                    tags=TAGS, **request,
                )
                break
            except ClientError as error:
                message = error.response.get("Error", {}).get("Message", "").lower()
                if attempt == 7 or not ("role" in message and ("assum" in message or "propagat" in message)):
                    raise
                time.sleep(10)
    state.update({
        "runtimeId": response["agentRuntimeId"],
        "runtimeArn": response["agentRuntimeArn"],
        "runtimeVersion": response["agentRuntimeVersion"],
        "status": response["status"],
    })
    write_json(STATE_FILE, state)
    print(json.dumps(state, indent=2), flush=True)
    wait_runtime(control, state)


def wait_runtime(control, state):
    deadline = time.monotonic() + 1200
    previous = None
    while time.monotonic() < deadline:
        result = control.get_agent_runtime(agentRuntimeId=state["runtimeId"])
        state["status"] = result["status"]
        if result.get("failureReason"):
            state["failureReason"] = result["failureReason"]
        write_json(STATE_FILE, state)
        if result["status"] != previous:
            print(f'Runtime status: {result["status"]}', flush=True)
            previous = result["status"]
        if result["status"] == "READY":
            return
        if result["status"] in ("CREATE_FAILED", "UPDATE_FAILED"):
            raise RuntimeError(result.get("failureReason", result["status"]))
        time.sleep(10)
    raise TimeoutError("Runtime is still starting; its resource IDs are saved in deployment.json")


def invoke(region, prompt):
    state = load_state()
    session_id = str(uuid.uuid4())
    client = boto3.client(
        "bedrock-agentcore", region_name=region,
        config=Config(read_timeout=300, retries={"max_attempts": 0}),
    )
    output = ROOT / ".local/results" / session_id
    output.mkdir(parents=True)
    write_json(output / "request.json", {"sessionId": session_id, "prompt": prompt})
    try:
        result = client.invoke_agent_runtime(
            agentRuntimeArn=state["runtimeArn"],
            runtimeSessionId=session_id, qualifier="DEFAULT",
            payload=json.dumps({"prompt": prompt, "actorId": "finance-demo"}).encode(),
        )
        body = result["response"].read().decode("utf-8", errors="replace")
        (output / "response.txt").write_text(body)
        print(body)
        print(f"Saved response: {output / 'response.txt'}")
    finally:
        try:
            stopped = client.stop_runtime_session(
                agentRuntimeArn=state["runtimeArn"], runtimeSessionId=session_id,
                qualifier="DEFAULT",
            )
            write_json(output / "stop.json", stopped)
        except ClientError as error:
            write_json(output / "stop-error.json", {"code": error.response["Error"]["Code"]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "prepare", "register", "deploy", "status", "invoke"))
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--image", default="finance-box-demo:direct")
    parser.add_argument("--prompt", default=(
        "Complete the demo trade: buy 2 AAPL shares for paper-alice, order demo-001, "
        "limit price 20000 cents. Query account and quote, check risk, request approval, "
        "execute only after approval, then reconcile the ledger. This is a paper trade."
    ))
    args = parser.parse_args()
    if args.command == "invoke":
        return invoke(args.region, args.prompt)
    if args.command == "status":
        state = load_state()
        control = boto3.client("bedrock-agentcore-control", region_name=args.region)
        result = control.get_agent_runtime(agentRuntimeId=state["runtimeId"])
        print(json.dumps(result, indent=2, default=str))
        return
    aws, desired = plan(args.region)
    print(json.dumps(desired, indent=2), flush=True)
    if args.command == "plan":
        return
    state = load_state()
    if state and (state["account"] != desired["account"] or state["region"] != args.region):
        raise RuntimeError("Saved deployment belongs to a different account or region")
    if args.command == "register":
        if not all(state.get(key) for key in ("imageUri", "roleArn", "clientToken")):
            raise RuntimeError("Run prepare first to push the image and save the execution role")
        create_runtime(aws, desired, state)
        return
    state.update({
        "account": desired["account"], "region": args.region,
        "clientToken": state.get("clientToken", str(uuid.uuid4())),
    })
    write_json(STATE_FILE, state)
    provision(aws, desired, state)
    push_image(aws, state, args.image)
    if args.command == "deploy":
        create_runtime(aws, desired, state)


if __name__ == "__main__":
    main()
