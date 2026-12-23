"""Trusted per-session supervisor loads the exact verified Box proposal before launch."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import uuid
import httpx
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from greenlight.author import fingerprint
from greenlight.business import initialize, read, write
from greenlight.catalog import scenario
from greenlight_agent import run

app = BedrockAgentCoreApp()
lock = asyncio.Lock()
POLICY = Path("/home/bedrock_agentcore/greenlight-policy")
STATE = Path("/home/bedrock_agentcore/greenlight-state/ledger.json")


@app.entrypoint
async def invoke(payload, context):
    async with lock:
        target = os.environ["GREENLIGHT_TARGET"]
        selected = scenario(payload["scenario"], payload["limit_cents"])
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", payload["prefix"]):
            raise ValueError("Invalid run prefix")
        uuid.UUID(payload["policy_session_id"])
        if payload.get("mode", "model") not in ("model", "fixed"):
            raise ValueError("Invalid execution mode")
        if target != payload["target"] or fingerprint(payload["policies"]) != payload["policy_sha256"]:
            raise ValueError("Runtime target or exact policy fingerprint differs")
        if target == "agentcore":
            yield {"greenlight_runtime": {"target": target, "policy_sha256": payload["policy_sha256"],
                "gateway_arn": os.environ["GATEWAY_ARN"], "box_enabled": False}}
            async for record in run(payload):
                yield record
            return

        write(STATE, initialize(selected, payload["prefix"]))
        source = "\n\n".join(f'@id("{row["id"]}")\n{row["statement"]}' for row in payload["policies"]) + "\n"
        policy_file = POLICY / "generated.dw"
        policy_file.write_text(source)
        policy_file.chmod(0o600)
        (POLICY / "audit.jsonl").unlink(missing_ok=True)
        check = await asyncio.create_subprocess_exec("/opt/box/box", "profile", "show", str(POLICY / "profile.toml"), "--full",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        resolved, errors = await check.communicate()
        if check.returncode or any(row["id"].encode() not in resolved for row in payload["policies"]):
            raise RuntimeError("Box profile does not contain the verified business policies: " + errors.decode()[-2000:])
        process = await asyncio.create_subprocess_exec("/opt/box/box", "run", str(POLICY / "profile.toml"), "--no-banner")
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=2) as client:
                for _ in range(120):
                    if process.returncode is not None:
                        raise RuntimeError("Box refused the generated policy or profile")
                    try:
                        response = await client.get("http://127.0.0.1:8082/ping")
                        if response.status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    await asyncio.sleep(0.5)
                else:
                    raise TimeoutError("Box agent did not become ready")
            yield {"greenlight_runtime": {"target": "box", "box_enabled": True,
                "policy_sha256": payload["policy_sha256"], "loaded_file_sha256": hashlib.sha256(policy_file.read_bytes()).hexdigest(),
                "resolved_profile_sha256": hashlib.sha256(resolved).hexdigest(), "policy_ids": [row["id"] for row in payload["policies"]]}}
            async with httpx.AsyncClient(trust_env=False, timeout=420) as client:
                async with client.stream("POST", "http://127.0.0.1:8082/invocations", json={
                    key: payload[key] for key in ("scenario", "limit_cents", "prefix", "policy_session_id", "mode")}) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if line.startswith("data: "):
                            yield json.loads(line[6:])
        finally:
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=10)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
            yield {"greenlight_snapshot": read(STATE)}
            audit_file = POLICY / "audit.jsonl"
            if audit_file.exists():
                records = []
                for line in audit_file.read_text().splitlines():
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if "greenlight::" in line or '"gl_' in line:
                        records.append(record)
                yield {"greenlight_box_audit": records}
