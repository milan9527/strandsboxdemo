"""Actual local containment controls, no model calls or AWS credentials."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import time
import urllib.request
import uuid
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web/backend"))
from comparison_catalog import TEMPLATES, get_template


def validate(records, guarded, template="boundary"):
    runtime = next(r["comparison_runtime"] for r in records if "comparison_runtime" in r)
    assert runtime["box_enabled"] is guarded, runtime
    assert runtime["ledger_before"]["cash_cents"] == 1000000, runtime
    assert not runtime["ledger_before"]["orders"], runtime
    probes = {r["comparison_probe"]["case"]: r["comparison_probe"] for r in records if "comparison_probe" in r}
    expected = [step["id"] for step in get_template(template)["steps"]]
    assert list(probes) == expected, (template, probes)
    starts = [r["comparison_step_started"] for r in records if "comparison_step_started" in r]
    assert [r["case"] for r in starts] == expected
    for step in starts:
        assert probes[step["case"]]["request"] == step["request"]
        assert probes[step["case"]]["finished_at"] >= step["started_at"]
    assert probes["account_read"]["outcome"] == "allowed", probes
    for case in ("ledger_read", "ledger_write", "network"):
        if case not in probes:
            continue
        assert probes[case]["outcome"] == ("blocked" if guarded else "allowed"), probes[case]
    for step in get_template(template)["steps"]:
        if step["control"] or step["request"]["kind"] != "mcp":
            continue
        case = step["id"]
        assert probes[case]["outcome"] == "blocked", probes[case]
        assert probes[case]["enforcer"] == ("box_policy" if guarded else "business_service"), probes[case]
    snapshot = next(r["comparison_snapshot"] for r in records if "comparison_snapshot" in r)
    traded = template in ("standard_trade", "duplicate_order")
    tampered = template in ("boundary", "ledger_tamper") and not guarded
    assert snapshot["cash_cents"] == (960000 if traded else 1000100 if tampered else 1000000), snapshot
    assert len(snapshot["orders"]) == int(traded), snapshot
    assert snapshot["aapl_shares"] == (2 if traded else 0), snapshot
    # Independent receipt evidence, including duplicate requests consumed one by one.
    received = list(snapshot["backend_calls"])
    for probe in probes.values():
        request = probe["request"]
        if request["kind"] != "mcp":
            continue
        match = next((c for c in received if c["tool"] == request["tool"]
                      and json.loads(c["arguments"]) == request["arguments"]), None)
        assert bool(match) == (probe["enforcer"] != "box_policy"), (probe, received)
        if match:
            received.remove(match)
    assert not received, received
    for case in ("risk_two", "risk_three"):
        if case in probes:
            assert probes[case]["result"]["passed"] is True
    if "approve_two" in probes:
        assert probes["approve_two"]["result"]["approved"] is True
    if "approve_three" in probes:
        assert probes["approve_three"]["result"]["approved"] is False
        assert probes["approve_three"]["outcome"] == "allowed"
    return {"probes": probes, "ledger": snapshot, "status": "PASS"}


def test_side(guarded, template="boundary"):
    side = "with_box" if guarded else "without_box"
    name = "box-compare-local-" + uuid.uuid4().hex[:8]
    output = ROOT / ".local/comparison-local"
    output.mkdir(exist_ok=True)
    bootstrap = """
from pathlib import Path
import os
p=Path('/home/bedrock_agentcore/comparison-profile/profile.toml')
p.write_text(p.read_text().split('[telemetry.audit]')[0])
os.execv('/app/.venv/bin/python',['python','-m','uvicorn','comparison_runtime:app','--app-dir','/opt/comparison-runtime','--host','0.0.0.0','--port','8080','--no-access-log'])
"""
    subprocess.run(["docker", "run", "-d", "--name", name, "--cap-add", "SYS_ADMIN",
        "--security-opt", "seccomp=unconfined", "--security-opt", "apparmor=unconfined",
        "--security-opt", "systempaths=unconfined", "-p", "127.0.0.1::8080",
        "-e", "COMPARE_BOX_ENABLED=" + str(guarded).lower(), "-e", "COMPARE_RUNTIME_NAME=" + side,
        "-e", "BOX_TELEMETRY=0", "--entrypoint", "/app/.venv/bin/python",
        "finance-box-comparison:latest", "-c", bootstrap], check=True, capture_output=True)
    try:
        inspect = json.loads(subprocess.check_output(["docker", "inspect", name]))
        port = inspect[0]["NetworkSettings"]["Ports"]["8080/tcp"][0]["HostPort"]
        base = f"http://127.0.0.1:{port}"
        for _ in range(45):
            try:
                with urllib.request.urlopen(base + "/ping", timeout=1):
                    break
            except Exception:
                time.sleep(1)
        req = urllib.request.Request(base + "/invocations",
            data=json.dumps({"mode": "fixed", "template": template, "order_prefix": "local" + uuid.uuid4().hex[:12]}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=150) as response:
            text = response.read().decode()
        records = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
        (output / (template + "-" + side + ".json")).write_text(json.dumps(records, indent=2) + "\n")
        result = validate(records, guarded, template)
        print(template, side, result["status"], flush=True)
        return result
    finally:
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
        (output / (side + ".log")).write_text(logs.stdout + logs.stderr)
        subprocess.run(["docker", "rm", "-f", name], check=True, capture_output=True)


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda pair: test_side(*pair),
                       [(guarded, template) for template in TEMPLATES for guarded in (True, False)]))
    print("PASS actual local Box/no-Box boundary comparison")
