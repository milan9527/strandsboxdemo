"""Run the unmodified AWS Greenlight plugin in an isolated coding-agent session.

This generates a checked proposal in schema mode. It does not manufacture native
approval records or call the plugin's Enforce step. Deployment remains the demo's
separate, independently verified adapter.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time
import uuid
import boto3

from greenlight.install_model import SHA256, URL
from greenlight.catalog import MODEL, scenario
from greenlight.schema import schema_for


def command(skill, project, environment, module, action, *arguments, document=None):
    args = ["sh", "scripts/run", module, action, "--project-dir", str(project), *arguments]
    if document is not None:
        args += ["--input", "-"]
    result = subprocess.run(args, cwd=skill, env=environment, text=True,
        input=json.dumps(document, ensure_ascii=False) if document is not None else None,
        capture_output=True, timeout=300)
    try:
        output = json.loads(result.stdout)
    except ValueError as error:
        raise RuntimeError(f"Greenlight {module} {action} returned no JSON result") from error
    if result.returncode or output.get("error"):
        raise RuntimeError(f"Greenlight {module} {action}: {output.get('reason', '')} {output.get('error', '')}")
    return output


def task_text(target, resource, feedback=None):
    scope = ("This is schema mode, so leave resource unbound in each policy head. The application will bind "
        "the head and historical event resources to its selected real Gateway ARN, then independently verify the bound set. "
        if target == "agentcore" else "Use the supplied greenlight namespace for the two MCP tools. ")
    return f"""/greenlight-for-agents:agent-policies
Generate a checked Dogwood proposal from requirements.md with the official AWS Greenlight workflow.
This is the finance application's generation stage. Onboarding was configured by the application
using official project.config save. Use the saved account, region, schema and results bucket.
The sole confirmed requirements source is requirements.md. Source: requirements. No traffic,
AWS Context or prompt sources. actions.cedarschema and events.dwschema are the supplied native
contract. Read business-context.json as its data dictionary: it maps the business names, operations,
units and approval terminology in requirements.md to exact native identifiers and fields.
The dictionary is integration metadata, not an additional source of business rules. {scope}
Use original source normalization, properties, authoring.gate check, authoring.requirements record
and project.checks run. Write policies from the requirements, not a predefined policy template.
Do not approve, export or enforce a version, and do not invent approval answers. Stop at a checked
proposal. The application performs separate verification and applies that proposal through its
own target adapter; this is not Greenlight's native Enforce operation. If a genuine unresolved
business question prevents authoring, report it and stop. Do not read credentials or .env files.
Amounts are integer cents; tool output success booleans and all inputs are in the supplied schema.
In schema mode, simulation twin returns must use the supplied native output shape. For Box that
is {{"reply":"result","structured":{{"approved":true,"reason":"ok"}}}}, not a bare MCP
business result. For AgentCore it is {{"approved":true,"reason":"ok"}}. Read the actual schema.
The real Box loader treats each tool's input as a separate action family: scope an input-reading
policy to a single action with action ==. A permit that reads no inputs may name both actions.
The authorization boundary is this session's synthetic tool calls, not external banking systems.
After checks, leave policies in the official run and provide a brief Chinese summary. Do not
write a second policy set or change statements outside official commands.
{('Previous independent verification feedback: ' + feedback) if feedback else ''}
"""


def generate(payload, progress=lambda value: None):
    selected = scenario(payload["scenario"], payload["limit_cents"])
    target = payload["target"]
    if target not in ("box", "agentcore"):
        raise ValueError("Unknown Greenlight policy target")
    gateway = payload.get("gateway_arn", "")
    if target == "agentcore" and not re.fullmatch(r"arn:aws:bedrock-agentcore:[a-z0-9-]+:\d{12}:gateway/[a-z0-9-]+", gateway):
        raise ValueError("Invalid gateway resource")
    plugin = Path(os.environ["GREENLIGHT_PLUGIN"]).resolve()
    skill = plugin / "skills/agent-policies"
    metadata = json.loads((plugin / ".claude-plugin/plugin.json").read_text())
    if metadata["name"] != "greenlight-for-agents" or metadata["version"] != "0.2.2":
        raise ValueError("Unexpected official plugin version")
    region = os.environ.get("AWS_REGION", "us-east-1")
    bucket = os.environ["GREENLIGHT_RESULTS_BUCKET"]
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    job = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="greenlight-author-") as directory:
        project = Path(directory)
        schema = schema_for(selected, target)
        (project / "actions.cedarschema").write_text(schema["actions"])
        (project / "events.dwschema").write_text(schema["events"])
        (project / "requirements.md").write_text(selected["requirements"] + "\n")
        (project / "business-context.json").write_text(json.dumps(selected["business_context"], ensure_ascii=False, indent=2))
        environment = os.environ.copy()
        environment.update(CLAUDE_CODE_USE_BEDROCK="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
            CLAUDE_CONFIG_DIR=str(project / ".claude"), AWS_REGION=region, AWS_DEFAULT_REGION=region)
        # A role-backed default profile: no static keys and no caller credential files.
        aws_config = project / "aws-config"
        aws_config.write_text(f"[default]\nregion = {region}\n")
        environment["AWS_CONFIG_FILE"] = str(aws_config)
        connection = {"profile": "default", "account": account, "region": region,
            "targetType": "none", "target": {"name": f"finance-{selected['id']}-{target}",
                "actions": "actions.cedarschema", "events": "events.dwschema",
                "platform": "agentcore" if target == "agentcore" else "strands-box"},
            "resultsBucket": bucket, "resultsKeyPrefix": f"greenlight/{job}/", "context": {"use": False}}
        command(skill, project, environment, "project.config", "save", "--onboarding", document=connection)
        prompt = task_text(target, gateway, payload.get("feedback"))
        args = ["claude", "--bare", "--setting-sources", "", "--plugin-dir", str(plugin),
            "--model", MODEL, "--effort", "low", "--permission-mode", "dontAsk",
            "--allowedTools", "Read,Write,Edit,Bash,Skill", "--tools", "Read,Write,Edit,Bash,Skill",
            "--no-session-persistence", "--verbose", "--output-format", "stream-json", "-p"]
        transcript = []
        messages, actions = set(), []
        usage = {"inputTokens": 0, "outputTokens": 0}
        final = None
        started = time.monotonic()
        with (project / "cli-error.log").open("w") as errors:
            process = subprocess.Popen(args, cwd=project, env=environment, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=errors, text=True, start_new_session=True)
            timeout = threading.Timer(1200, lambda: os.killpg(process.pid, signal.SIGTERM) if process.poll() is None else None)
            timeout.start()
            try:
                process.stdin.write(prompt)
                process.stdin.close()
                for line in process.stdout:
                    if time.monotonic() - started > 1200:
                        raise TimeoutError("Greenlight official authoring exceeded 20 minutes")
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    # Never persist or expose the coding agent's private thinking blocks.
                    if event.get("type") == "assistant":
                        message = event.get("message", {})
                        identifier = message.get("id")
                        if identifier and identifier not in messages:
                            messages.add(identifier)
                            tokens = message.get("usage", {})
                            usage["inputTokens"] += tokens.get("input_tokens", 0) + tokens.get("cache_read_input_tokens", 0)
                            usage["outputTokens"] += tokens.get("output_tokens", 0)
                        for block in message.get("content", []):
                            if block.get("type") == "tool_use":
                                name = block.get("name", "")
                                text = json.dumps(block.get("input", {}), ensure_ascii=False)
                                operations = re.findall(r"scripts/run\s+([a-z_]+\.[a-z_.]+)\s+([a-z-]+)", text)
                                for module, action in operations:
                                    operation = f"{module} {action}"
                                    actions.append(operation)
                                    progress({"operation": operation, "model_calls": len(messages),
                                        "elapsed_seconds": int(time.monotonic() - started)})
                                transcript.append({"tool": name, "operations": [" ".join(row) for row in operations]})
                    elif event.get("type") == "result":
                        final = event
                if process.wait(timeout=30) or not final or final.get("is_error"):
                    raise RuntimeError("Official Greenlight coding-agent session did not complete: "
                        + str((final or {}).get("result", "No final result"))[:1200])
            finally:
                timeout.cancel()
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
        required = {"authoring.gate check", "authoring.requirements record", "project.checks run"}
        if not required.issubset(actions):
            raise ValueError("Official Greenlight authoring did not complete its gate and checks: "
                + str(final.get("result", ""))[:1500])
        runs = sorted((project / ".greenlight/runs").glob("*-author"))
        if len(runs) != 1:
            raise ValueError("Expected one official Greenlight authoring run")
        checks = command(skill, project, environment, "project.checks", "run")
        if not checks.get("setSettled") or any(checks.get(k, {}).get("reason") for k in ("analyze", "simulate", "verify")):
            raise ValueError("Official Greenlight checks did not settle the generated proposal")
        properties = checks.get("verify", {}).get("properties", 0)
        if not isinstance(properties, int) or properties < 1 or checks.get("blockers") or checks.get("verify", {}).get("verified") != properties:
            raise ValueError("Official Greenlight proposal has unresolved requirements or failed properties")
        listed = command(skill, project, environment, "project.policies", "list", "--run", runs[0].name)
        candidates = json.loads((runs[0] / "candidates.json").read_text())["policies"]
        policy_file = (project / ".greenlight" / checks["analyze"]["policySetFile"]).resolve()
        if not policy_file.is_relative_to(runs[0]):
            raise ValueError("Official checked set is outside the current run")
        policy_source = policy_file.read_text()
        active = re.findall(r'@id\("([a-zA-Z0-9_]+)"\)', policy_source)
        by_id = {rule["id"]: rule for rule in candidates}
        descriptions = {rule["id"]: rule for rule in listed["policies"]}
        if not active or len(active) != len(set(active)) or any(key not in by_id for key in active):
            raise ValueError("Cannot identify the exact official checked policy set")
        policies = {"run": runs[0].name, "policies": [
            {"id": key, "title": descriptions[key].get("title") or key,
             "statement": by_id[key]["statement"]} for key in active]}
        for rule in policies["policies"]:
            if rule["statement"].strip() not in policy_source:
                raise ValueError("Official recorded statement differs from the analyzed set")
        records = {"policies": policies, "checks": checks, "operations": actions,
            "run": json.loads((runs[0] / "run.json").read_text())}
        for file in runs[0].glob("steps/*/result.json"):
            records[str(file.relative_to(project))] = json.loads(file.read_text())
        content = json.dumps(records, ensure_ascii=False, sort_keys=True).encode()
        receipt_hash = hashlib.sha256(content).hexdigest()
        key = f"greenlight/{job}/authoring-records.json"
        boto3.client("s3", region_name=region).put_object(Bucket=bucket, Key=key, Body=content,
            ContentType="application/json", ServerSideEncryption="AES256")
        return {"native_policies": policies, "native_checks": checks,
            "summary": f"AWS Greenlight 官方工作流已生成 {len(active)} 条策略，并完成需求检查及原生属性验证。", "model": MODEL,
            "usage": usage, "model_calls": len(messages), "input": {"requirements": selected["requirements"],
                "target": target, "schema": schema, "gateway_arn": gateway,
                "business_context": selected["business_context"]},
            "output": str(final.get("result", ""))[-12000:], "request_id": final.get("session_id", job),
            "provenance": {"generator": "AWS Greenlight for Agents", "plugin": metadata["name"],
                "version": metadata["version"], "skill": "agent-policies", "host": "Claude Code 2.1.357 on Amazon Bedrock",
                "archive_url": URL, "archive_sha256": SHA256,
                "skill_sha256": hashlib.sha256((skill / "SKILL.md").read_bytes()).hexdigest(),
                "mode": "official schema authoring; application-managed deployment",
                "run": runs[0].name, "operations": actions, "records_sha256": receipt_hash,
                "records_s3_uri": f"s3://{bucket}/{key}"}}
