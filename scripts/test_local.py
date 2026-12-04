#!/usr/bin/env python3
"""Exercise actual Box/MCP enforcement in a disposable local ARM64 container, without a model."""
import json
from pathlib import Path
import subprocess
import time
import urllib.request
import uuid

from test_runtime import parse_stream

ROOT = Path(__file__).resolve().parents[1]


def main():
    name = "finance-box-test-" + uuid.uuid4().hex[:8]
    output = ROOT / ".local" / name
    output.mkdir(parents=True)
    # Disable only the cloud log exporter for this local test; policies stay identical.
    bootstrap = """
from pathlib import Path
import os
p=Path('/home/bedrock_agentcore/box-profile/profile.toml')
p.write_text(p.read_text().split('[telemetry.audit]')[0].replace('127.0.0.1:8082', '0.0.0.0:8080'))
os.execv('/opt/box/box',['box','run',str(p),'--no-banner'])
"""
    command = ["docker", "run", "-d", "--name", name, "--cap-add", "SYS_ADMIN",
               "--security-opt", "seccomp=unconfined", "--security-opt", "apparmor=unconfined",
               "--security-opt", "systempaths=unconfined", "-p", "127.0.0.1::8080",
               "-e", "BOX_TELEMETRY=0", "--entrypoint", "/app/.venv/bin/python",
               "finance-box-demo:direct", "-c", bootstrap]
    subprocess.run(command, check=True, capture_output=True, text=True)
    passed = False
    try:
        inspect = json.loads(subprocess.check_output(["docker", "inspect", name]))
        port = inspect[0]["NetworkSettings"]["Ports"]["8080/tcp"][0]["HostPort"]
        base = f"http://127.0.0.1:{port}"
        for _ in range(60):
            try:
                with urllib.request.urlopen(base + "/ping", timeout=1) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(1)
                state = subprocess.check_output(["docker", "inspect", "-f", "{{.State.Running}}", name], text=True)
                if state.strip() != "true":
                    raise RuntimeError("Box container stopped during startup")
        else:
            raise TimeoutError("Local Box health check timed out")
        request = urllib.request.Request(base + "/invocations", data=b'{"mode":"verify"}',
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=180) as response:
            text = response.read().decode()
        (output / "response.txt").write_text(text)
        records = parse_stream(text)
        result = next(item["verification"] for item in records if "verification" in item)
        (output / "verification.json").write_text(json.dumps(result, indent=2) + "\n")
        assert result["status"] == "PASS"
        passed = True
        print(json.dumps({"status": result["status"], "denied_calls": result["denied_calls"],
                          "boundary_checks": len(result["boundary_checks"]), "evidence": str(output)}, indent=2))
    finally:
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
        (output / "container.log").write_text(logs.stdout + logs.stderr)
        if not passed:
            print((logs.stdout + logs.stderr)[-6000:])
        subprocess.run(["docker", "rm", "-f", name], check=True, capture_output=True)


if __name__ == "__main__":
    main()
