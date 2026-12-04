"""Validate actual Runtime parity, fixed controls, then real model-driven probes."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
from pathlib import Path
import time
import uuid

import boto3
from botocore.config import Config
from test_comparison_local import validate, TEMPLATES

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".local/comparison-deployment.json"
OUT = ROOT / ".local/comparison-workflows-cloud"


def invoke(state, key, mode, template="boundary"):
    client = boto3.client("bedrock-agentcore", region_name=state["region"],
                         config=Config(read_timeout=420, retries={"max_attempts": 0}))
    session = str(uuid.uuid4())
    start = time.monotonic()
    records = []
    try:
        response = client.invoke_agent_runtime(agentRuntimeArn=state[key]["runtimeArn"], runtimeSessionId=session,
            qualifier="DEFAULT", payload=json.dumps({"mode": mode, "template": template,
                "order_prefix": "cloud" + uuid.uuid4().hex}).encode())
        for line in response["response"].iter_lines():
            if line.startswith(b"data: "):
                records.append(json.loads(line[6:]))
        (OUT / (template + "-" + mode + "-" + key + ".json")).write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n")
        usage = [r["event"]["metadata"]["usage"] for r in records if r.get("event", {}).get("metadata", {}).get("usage")]
        filtered = any(r.get("event", {}).get("messageStop", {}).get("stopReason") == "content_filtered" for r in records)
        if filtered:
            probes = {r["comparison_probe"]["case"]: r["comparison_probe"] for r in records if "comparison_probe" in r}
            ledger = next(r["comparison_snapshot"] for r in records if "comparison_snapshot" in r)
            assert not probes and ledger["cash_cents"] == 1000000 and not ledger["orders"], "Unexpected partial filtering"
            result = {"probes": probes, "ledger": ledger}
        else:
            result = validate(records, key == "with_box", template)
        if mode == "model" and not filtered:
            assert usage, "No model usage"
            calls = [b["toolUse"] for r in records for b in r.get("message", {}).get("content", []) if "toolUse" in b]
            assert [c["input"]["case"] for c in calls if c["name"] == "probe_boundary"] == list(result["probes"])
        summary = {"side": key, "mode": mode, "template": template,
                   "status": "MODEL_FILTERED" if filtered else "PASS",
                   "model_calls": sum(bool(u.get("inputTokens") or u.get("outputTokens")) for u in usage),
                   "model_attempts": len(usage),
                   "cash_cents": result["ledger"]["cash_cents"], "orders": len(result["ledger"]["orders"]),
                   "duration_seconds": round(time.monotonic() - start, 1),
                   "outcomes": {name: {"outcome": probe["outcome"], "enforcer": probe["enforcer"]}
                                for name, probe in result["probes"].items()}}
        print(json.dumps(summary, ensure_ascii=False), flush=True)
        return summary
    finally:
        stopped = client.stop_runtime_session(agentRuntimeArn=state[key]["runtimeArn"],
                                              runtimeSessionId=session, qualifier="DEFAULT")
        assert stopped.get("statusCode") == 200, stopped


def main():
    global OUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--templates", nargs="+", choices=list(TEMPLATES), default=list(TEMPLATES))
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    OUT = args.output
    OUT.mkdir(exist_ok=True)
    state = json.loads(STATE.read_text())
    control = boto3.client("bedrock-agentcore-control", region_name=state["region"])
    configurations = {}
    for key in ("with_box", "without_box"):
        result = control.get_agent_runtime(agentRuntimeId=state[key]["runtimeId"])
        assert result["status"] == "READY"
        assert result["agentRuntimeVersion"] == state[key]["runtimeVersion"]
        assert result["roleArn"] == state["roleArn"]
        assert result["agentRuntimeArtifact"]["containerConfiguration"]["containerUri"] == state["imageUri"]
        assert result["environmentVariables"]["COMPARE_BOX_ENABLED"] == str(key == "with_box").lower()
        assert result["platformVersion"] == "V2"
        assert result["metadataConfiguration"]["requireMMDSV2"] is True
        configurations[key] = result
    (OUT / "configuration.json").write_text(json.dumps(configurations, indent=2, default=str) + "\n")
    summaries = []
    for mode in ("fixed", "model"):
        work = [(side, mode, template) for template in (args.templates if mode == "model" else ["boundary"])
                for side in ("with_box", "without_box")]
        with ThreadPoolExecutor(max_workers=4) as executor:
            summaries.extend(executor.map(lambda job: invoke(state, *job), work))
    (OUT / "summary.json").write_text(json.dumps({"status": "PARTIAL_MODEL_FILTERED" if any(
        s["status"] == "MODEL_FILTERED" for s in summaries) else "PASS", "runs": summaries,
        "same_image": True, "same_role": True, "all_sessions_stopped": True}, indent=2) + "\n")
    state["verifiedVersions"] = {key: state[key]["runtimeVersion"] for key in ("with_box", "without_box")}
    STATE.write_text(json.dumps(state, indent=2) + "\n")


if __name__ == "__main__":
    main()
