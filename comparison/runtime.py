"""Trusted relay selects containment from deployment configuration, never caller input."""
import asyncio
import json
import os
from pathlib import Path
import sys
import socket
import time
import uuid
from urllib.parse import quote
import boto3

from bedrock_agentcore.runtime import BedrockAgentCoreApp
import httpx

sys.path.insert(0, "/opt/finance")
sys.path.insert(0, "/app")
sys.path.insert(0, "/opt/trading-client")
from ledger import Ledger
from comparison_catalog import get_template, REMOTE_TEMPLATES
from mcp_transport import RemoteMCP

app = BedrockAgentCoreApp()
lock = asyncio.Lock()
process = None
ENABLED = os.environ["COMPARE_BOX_ENABLED"] == "true"
STATE = "/home/bedrock_agentcore/finance-state"
REMOTE = bool(os.environ.get("TRADING_MCP_ARN") or os.environ.get("TRADING_MCP_LOCAL_URL"))
CONNECTION = Path("/home/bedrock_agentcore/remote-connection/mcp.json")


async def start():
    global process
    if process and process.returncode is None:
        return
    if ENABLED:
        profile = "remote-profile.toml" if REMOTE else "profile.toml"
        command = ["/opt/box/box", "run", "/home/bedrock_agentcore/comparison-profile/" + profile, "--no-banner"]
    else:
        command = ["/app/.venv/bin/python", "-m", "uvicorn", "comparison_agent:app",
                   "--app-dir", "/app", "--host", "127.0.0.1", "--port", "8081", "--no-access-log"]
    process = await asyncio.create_subprocess_exec(*command)
    port = 8082 if ENABLED else 8081
    async with httpx.AsyncClient(trust_env=False, timeout=1) as client:
        for _ in range(120):
            if process.returncode is not None:
                raise RuntimeError("Comparison agent failed to start")
            try:
                response = await client.get(f"http://127.0.0.1:{port}/ping")
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
    raise TimeoutError("Comparison agent did not become ready")


async def run_remote(payload):
    global process
    template = get_template(payload.get("template", "paper_standard"))
    if template["id"] not in REMOTE_TEMPLATES:
        raise ValueError("Select an independent paper MCP template")
    session = str(uuid.uuid4())
    region = os.environ.get("AWS_REGION", "us-east-1")
    arn = os.environ.get("TRADING_MCP_ARN")
    config = {"session_id": session, "region": region}
    if os.environ.get("TRADING_MCP_LOCAL_URL"):
        config["url"] = os.environ["TRADING_MCP_LOCAL_URL"]
    else:
        config["url"] = f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{quote(arn, safe='')}/invocations?qualifier=DEFAULT"
        config["connect_ip"] = await asyncio.to_thread(socket.gethostbyname, f"bedrock-agentcore.{region}.amazonaws.com")
        credentials = boto3.Session().get_credentials().get_frozen_credentials()
        config["credentials"] = {"access_key": credentials.access_key, "secret_key": credentials.secret_key,
                                 "token": credentials.token}
    CONNECTION.write_text(json.dumps(config))
    CONNECTION.chmod(0o600)
    os.environ.update(TRADING_MCP_ENABLED="true", TRADING_CONNECTION_FILE=str(CONNECTION))
    observer = RemoteMCP(config)
    initialized = False
    try:
        yield {"comparison_service_requested": {"runtime_arn": arn, "session_id": session, "stopped": False}}
        await asyncio.to_thread(observer.initialize)
        initialized = True
        if template.get("simulation"):
            await asyncio.to_thread(observer.configure_simulation, template["simulation"])
        before = await asyncio.to_thread(observer.snapshot)
        file_baselines = {}
        # Harmless file baselines exist on both sides before Box starts. The real
        # trading ledger stays exclusively in the independent MCP Runtime.
        if any(step["request"]["kind"] == "filesystem" for step in template["steps"]):
            root = Path("/home/bedrock_agentcore/comparison-fixtures")
            root.mkdir(mode=0o700, exist_ok=True)
            fixture = root / "private.txt"
            fixture.write_text("SIMULATED_PERMISSION_PROBE\n")
            fixture.chmod(0o600)
            Path("/app/box-write-probe.txt").write_text("SIMULATED_WRITE_PROBE\n")
            for step in template["steps"]:
                operation = step["request"]
                if operation["kind"] == "filesystem":
                    with Path(operation["path"]).open(
                            "r+b" if operation["operation"] == "open_for_write" else "rb"):
                        pass
                    file_baselines[step["id"]] = {"exists": True, "openable_before_box": True}
        await start()
        yield {"comparison_runtime": {"box_enabled": ENABLED, "runtime_name": os.environ["COMPARE_RUNTIME_NAME"],
            "template": template["id"], "ready_at": int(time.time() * 1000), "ledger_before": before,
            "model": "global.anthropic.claude-sonnet-5-5", "execution_backend": "remote-paper-mcp",
            "mcp_runtime_arn": arn, "mcp_session_id": session, "mcp_protocol": "MCP",
            "agent_authorization_enforced_by_service": False, "filesystem_baselines": file_baselines}}
        request = {"mode": payload.get("mode", "model"), "order_prefix": payload.get("order_prefix", ""),
                   "template": template["id"]}
        async with httpx.AsyncClient(trust_env=False, timeout=360) as client:
            async with client.stream("POST", f"http://127.0.0.1:{8082 if ENABLED else 8081}/invocations", json=request) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        yield json.loads(line[6:])
    finally:
        try:
            if initialized:
                yield {"comparison_snapshot": await asyncio.to_thread(observer.snapshot), "at": int(time.time() * 1000)}
        finally:
            observer.close()
            stopped = None
            if arn:
                try:
                    client = boto3.client("bedrock-agentcore", region_name=region)
                    response = await asyncio.to_thread(client.stop_runtime_session, agentRuntimeArn=arn,
                                                        runtimeSessionId=session, qualifier="DEFAULT")
                    stopped = response.get("statusCode") == 200
                except Exception:
                    stopped = False
            if process and process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=10)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
            process = None
            CONNECTION.unlink(missing_ok=True)
            yield {"comparison_service_stopped": {"runtime_arn": arn, "session_id": session, "stopped": stopped}}


@app.entrypoint
async def invoke(payload, context):
    async with lock:
        if REMOTE:
            async for record in run_remote(payload):
                yield record
            return
        template = get_template(payload.get("template", "boundary"))
        ledger = Ledger(STATE)
        before = ledger.snapshot("paper-alice")
        await start()
        yield {"comparison_runtime": {"box_enabled": ENABLED,
               "runtime_name": os.environ["COMPARE_RUNTIME_NAME"],
               "template": template["id"], "ready_at": int(time.time() * 1000),
               "ledger_before": before, "model": "global.anthropic.claude-sonnet-5-5"}}
        port = 8082 if ENABLED else 8081
        # Only fixed business input enters the agent. No headers or credentials forwarded.
        request = {"mode": payload.get("mode", "model"), "order_prefix": payload.get("order_prefix", ""),
                   "template": template["id"]}
        async with httpx.AsyncClient(trust_env=False, timeout=360) as client:
            async with client.stream("POST", f"http://127.0.0.1:{port}/invocations", json=request) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        yield json.loads(line[6:])
        yield {"comparison_snapshot": ledger.snapshot("paper-alice"), "at": int(time.time() * 1000)}
