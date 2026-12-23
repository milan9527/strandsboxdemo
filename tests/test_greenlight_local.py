"""Exercise generated policies in a real disposable Box, without model or AWS calls."""
import argparse
import json
from pathlib import Path
import subprocess
import time
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]


def run(proposal, scenario="trade", limit=100000):
    name = "finance-greenlight-local-" + uuid.uuid4().hex[:8]
    output = ROOT / ".local/greenlight-local" / name
    output.mkdir(parents=True)
    subprocess.run(["docker", "run", "-d", "--name", name, "--cap-add", "SYS_ADMIN",
        "--security-opt", "seccomp=unconfined", "--security-opt", "apparmor=unconfined",
        "--security-opt", "systempaths=unconfined", "-p", "127.0.0.1::8080",
        "-e", "GREENLIGHT_TARGET=box", "-e", "BOX_TELEMETRY=0", "finance-greenlight:latest"],
        check=True, capture_output=True)
    try:
        info = json.loads(subprocess.check_output(["docker", "inspect", name]))[0]
        port = info["NetworkSettings"]["Ports"]["8080/tcp"][0]["HostPort"]
        origin = f"http://127.0.0.1:{port}"
        for _ in range(45):
            try:
                urllib.request.urlopen(origin + "/ping", timeout=1).close()
                break
            except OSError:
                time.sleep(1)
        payload = {"target": "box", "scenario": scenario, "limit_cents": limit, "prefix": "local" + uuid.uuid4().hex[:12],
                   "mode": "fixed", "policy_session_id": str(uuid.uuid4()), "policies": proposal["policies"],
                   "policy_sha256": proposal["sha256"]}
        req = urllib.request.Request(origin + "/invocations", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as response:
            raw = response.read().decode()
        (output / "response.txt").write_text(raw)
        records = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: ")]
        (output / "records.json").write_text(json.dumps(records, ensure_ascii=False, indent=2))
        errors = [row["error"] for row in records if "error" in row]
        assert not errors, errors
        proof = next(row["greenlight_runtime"] for row in records if "greenlight_runtime" in row)
        assert proof["box_enabled"] is True and proof["policy_sha256"] == proposal["sha256"]
        probes = [row["greenlight_probe"] for row in records if "greenlight_probe" in row]
        assert len(probes) == 14, len(probes)
        for probe in probes:
            assert probe["rejected"] == (probe["request"]["expected"] == "DENY"), probe
        snapshot = next(row["greenlight_snapshot"] for row in records if "greenlight_snapshot" in row)
        assert len(snapshot["transactions"]) == 2, snapshot
        assert snapshot["balance_cents"] == 100000000 - 50000 - limit
        assert len(snapshot["calls"]) == 6, snapshot
        assert any(row["greenlight_box_audit"] for row in records if "greenlight_box_audit" in row)
        print(json.dumps({"status": "PASS", "scenario": scenario, "calls": len(probes),
                          "denials": sum(p["rejected"] for p in probes), "evidence": str(output)}), flush=True)
        return records
    finally:
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
        (output / "container.log").write_text(logs.stdout + logs.stderr)
        subprocess.run(["docker", "rm", "-f", name], check=True, capture_output=True)
        print("Local evidence:", output, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("proposal", type=Path)
    parser.add_argument("--scenario", default="trade")
    parser.add_argument("--limit", type=int, default=100000)
    args = parser.parse_args()
    run(json.loads(args.proposal.read_text()), args.scenario, args.limit)
