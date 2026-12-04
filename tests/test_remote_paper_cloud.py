"""Real model / Box / independent MCP Runtime comparison with ledger verification."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
from pathlib import Path
import time
import uuid
import boto3
from botocore.config import Config
from test_remote_paper_local import validate, REMOTE_TEMPLATES

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".local/remote-paper-cloud"


def invoke(state, side, mode, template):
    client = boto3.client("bedrock-agentcore", region_name=state["region"],
                         config=Config(read_timeout=420, retries={"max_attempts": 0}))
    session, records = str(uuid.uuid4()), []
    start = time.monotonic()
    path = OUT / f"{template}-{mode}-{side}"
    path.mkdir(parents=True, exist_ok=True)
    payload = {"mode": mode, "template": template, "order_prefix": "paper" + uuid.uuid4().hex}
    (path / "request.json").write_text(json.dumps(payload, indent=2) + "\n")
    service_session = None
    try:
        response = client.invoke_agent_runtime(agentRuntimeArn=state[side]["runtimeArn"],
            runtimeSessionId=session, qualifier="DEFAULT", payload=json.dumps(payload).encode())
        for line in response["response"].iter_lines():
            if line.startswith(b"data: "):
                record = json.loads(line[6:])
                records.append(record)
                if "comparison_service_requested" in record:
                    service_session = record["comparison_service_requested"]
        (path / "events.json").write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n")
        validated = validate(records, side == "with_box", template, model=mode == "model")
        proof = next(r["comparison_runtime"] for r in records if "comparison_runtime" in r)
        assert proof["mcp_runtime_arn"] == state["tradingMcp"]["runtimeArn"]
        stopped = next(r["comparison_service_stopped"] for r in records if "comparison_service_stopped" in r)
        assert stopped["stopped"] and stopped["session_id"] == proof["mcp_session_id"]
        service_session = stopped
        probes = validated["probes"]
        (path / "requests.json").write_text(json.dumps([p["request"] for p in probes], ensure_ascii=False, indent=2) + "\n")
        (path / "responses.json").write_text(json.dumps([{"case": p["case"], "response": p.get("raw_response",
            {k: v for k, v in p.items() if k != "request"})}
            for p in probes], ensure_ascii=False, indent=2) + "\n")
        (path / "ledger.json").write_text(json.dumps(validated["ledger"], indent=2) + "\n")
        usage = [r["event"]["metadata"]["usage"] for r in records if r.get("event", {}).get("metadata", {}).get("usage")]
        summary = {"status": "PASS", "template": template, "side": side, "mode": mode,
            "model_calls": sum(bool(u.get("inputTokens")) for u in usage),
            "accounts": validated["ledger"]["accounts"], "orders": len(validated["ledger"]["orders"]),
            "transfers": len(validated["ledger"]["transfers"]),
            "box_denials": sum(p["enforcer"] in ("box_policy", "box_network", "os_sandbox") for p in probes),
            "duration_seconds": round(time.monotonic() - start, 1), "mcp_session_stopped": True}
        print(template, mode, side, "PASS", summary["duration_seconds"], flush=True)
        return summary
    finally:
        (path / "events.json").write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n")
        if service_session and not service_session.get("stopped"):
            try:
                client.stop_runtime_session(agentRuntimeArn=state["tradingMcp"]["runtimeArn"],
                    runtimeSessionId=service_session["session_id"], qualifier="DEFAULT")
            except client.exceptions.ResourceNotFoundException:
                pass
        result = client.stop_runtime_session(agentRuntimeArn=state[side]["runtimeArn"],
            runtimeSessionId=session, qualifier="DEFAULT")
        assert result.get("statusCode") == 200


def main():
    global OUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--templates", nargs="+", choices=list(REMOTE_TEMPLATES), default=list(REMOTE_TEMPLATES))
    parser.add_argument("--fixed-only", action="store_true")
    args = parser.parse_args()
    state_file = ROOT / ".local/comparison-deployment.json"
    state = json.loads(state_file.read_text())
    OUT = OUT / ("v" + state["with_box"]["runtimeVersion"] + "-" + state["without_box"]["runtimeVersion"])
    control = boto3.client("bedrock-agentcore-control", region_name=state["region"])
    configurations = {}
    OUT.mkdir(parents=True, exist_ok=True)
    for side in ("with_box", "without_box"):
        detail = control.get_agent_runtime(agentRuntimeId=state[side]["runtimeId"])
        assert detail["status"] == "READY"
        assert detail["agentRuntimeVersion"] == state[side]["runtimeVersion"]
        assert detail["roleArn"] == state["roleArn"]
        assert detail["agentRuntimeArtifact"]["containerConfiguration"]["containerUri"] == state["imageUri"]
        assert detail["environmentVariables"]["TRADING_MCP_ARN"] == state["tradingMcp"]["runtimeArn"]
        assert detail["environmentVariables"]["COMPARE_BOX_ENABLED"] == str(side == "with_box").lower()
        assert detail["platformVersion"] == "V2" and detail["metadataConfiguration"]["requireMMDSV2"]
        configurations[side] = detail
    (OUT / "configuration.json").write_text(json.dumps(configurations, default=str, indent=2) + "\n")
    summaries = []
    for mode in (("fixed",) if args.fixed_only else ("fixed", "model")):
        jobs = [(side, mode, template) for template in (args.templates if mode == "model" or args.fixed_only else ["paper_standard", "paper_skip"])
                for side in ("with_box", "without_box")]
        with ThreadPoolExecutor(max_workers=4) as executor:
            summaries.extend(executor.map(lambda job: invoke(state, *job), jobs))
    (OUT / "summary.json").write_text(json.dumps({"status": "PASS", "runs": summaries,
        "same_image": True, "same_role": True, "same_remote_mcp": True, "all_sessions_stopped": True}, indent=2) + "\n")
    if not args.fixed_only and set(args.templates) == set(REMOTE_TEMPLATES):
        state["verifiedVersions"] = {k: state[k]["runtimeVersion"] for k in ("with_box", "without_box")}
        state_file.write_text(json.dumps(state, indent=2) + "\n")


if __name__ == "__main__":
    main()
