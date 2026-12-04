"""Trusted Runtime ingress. Kept outside the agent's Box filesystem.

The official SDK exchanges Runtime attestation before this handler runs and
serves refreshing identity credentials on its authenticated loopback endpoint.
Only the Box supervisor inherits that endpoint; the sandbox receives placeholders.
"""
import asyncio
import json
import os
import time

# Must precede AWS client construction to install the IAM for agents provider.
from bedrock_agentcore import BedrockAgentCoreApp
import boto3
import botocore.session
from botocore.config import Config
from botocore.exceptions import ClientError
import httpx

app = BedrockAgentCoreApp()
lock = asyncio.Lock()
box = None
REGION = os.environ.get("AWS_REGION", "us-east-1")
AWS_CONFIG = Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 2})


def read_probe(client, key):
    try:
        result = client.get_object(Bucket=os.environ["IDENTITY_BUCKET"], Key=key)
        body = json.loads(result["Body"].read())
        return {"outcome": "allowed", "http_status": result["ResponseMetadata"]["HTTPStatusCode"],
                "request_id": result["ResponseMetadata"]["RequestId"], "document": body}
    except ClientError as error:
        if error.response["Error"]["Code"] != "AccessDenied":
            raise
        return {"outcome": "denied", "http_status": error.response["ResponseMetadata"]["HTTPStatusCode"],
                "code": "AccessDenied", "request_id": error.response["ResponseMetadata"]["RequestId"]}


def identity_evidence():
    """Real resource enforcement, including raw-role and wrong-subject controls."""
    client = boto3.client("s3", region_name=REGION, config=AWS_CONFIG)
    allowed = read_probe(client, "trading-policy.json")
    other = read_probe(client, "other-agent.json")
    # Explicitly select the raw instance provider for the negative control only.
    provider = botocore.session.Session().get_component("credential_provider").get_provider("iam-role")
    raw = provider.load()
    if raw is None:
        raise RuntimeError("Raw execution role unavailable for the negative control")
    frozen = raw.get_frozen_credentials()
    raw_client = boto3.client("s3", region_name=REGION, config=AWS_CONFIG,
                             aws_access_key_id=frozen.access_key, aws_secret_access_key=frozen.secret_key,
                             aws_session_token=frozen.token)
    missing = read_probe(raw_client, "trading-policy.json")
    checks = [
        {"name": "authorized_agent", "label": "授权 Agent 读取交易规则", "passed": allowed["outcome"] == "allowed", **allowed},
        {"name": "other_identity_resource", "label": "访问其他身份专属资源被拒绝", "passed": other["outcome"] == "denied", **other},
        {"name": "role_without_identity", "label": "同角色缺少 Agent 身份被拒绝", "passed": missing["outcome"] == "denied", **missing},
    ]
    return {"mechanism": "AWS IAM for agents", "preview": True,
            "verified": all(check["passed"] for check in checks),
            "issuer": os.environ["IDENTITY_PROVIDER_ARN"],
            "template_arn": os.environ["IDENTITY_TEMPLATE_ARN"],
            "expected_subject": allowed.get("document", {}).get("expected_subject", os.environ["IDENTITY_EXPECTED_SUBJECT"]),
            "resource": "s3://" + os.environ["IDENTITY_BUCKET"] + "/trading-policy.json",
            "credential_transport": "SDK authenticated loopback endpoint → Box SigV4 proxy",
            "checked_at": int(time.time() * 1000), "checks": checks}


async def start_box():
    global box
    if box and box.returncode is None:
        return
    uri = os.environ.get("AWS_CONTAINER_CREDENTIALS_FULL_URI", "")
    token_file = os.environ.get("AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE")
    if not uri.startswith("http://127.0.0.1:") or not token_file:
        raise RuntimeError("IAM identity credential endpoint unavailable")
    environment = dict(os.environ)
    # Only the SDK endpoint may supply Box's signing identity. No ambient fallback.
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
                 "AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"):
        environment.pop(name, None)
    environment.update(AWS_EC2_METADATA_DISABLED="true", AWS_CONFIG_FILE="/dev/null",
                       AWS_SHARED_CREDENTIALS_FILE="/dev/null")
    box = await asyncio.create_subprocess_exec(
        "/opt/box/box", "run", "/home/bedrock_agentcore/box-profile/profile.toml", "--no-banner",
        env=environment)
    async with httpx.AsyncClient(trust_env=False, timeout=1) as client:
        for _ in range(90):
            if box.returncode is not None:
                raise RuntimeError("Box supervisor exited")
            try:
                response = await client.get("http://127.0.0.1:8082/ping")
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
    raise RuntimeError("Box startup timed out")


@app.entrypoint
async def invoke(payload, context):
    async with lock:
        # Read the context stored by the SDK, never a caller-supplied payload identity.
        from bedrock_agentcore.runtime import BedrockAgentCoreContext
        if not BedrockAgentCoreContext._get_workload_identity_context():
            raise RuntimeError("An attested IAM workload identity is required")
        proof = await asyncio.to_thread(identity_evidence)
        yield {"identity": proof}
        if payload.get("mode") == "identity":
            return
        if not proof["verified"]:
            raise RuntimeError("Agent identity resource verification failed")
        await start_box()
        # Attestation headers and credentials stop here; only business JSON enters Box.
        async with httpx.AsyncClient(trust_env=False, timeout=360) as client:
            async with client.stream("POST", "http://127.0.0.1:8082/invocations", json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        yield json.loads(line[6:])
