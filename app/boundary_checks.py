"""Fixed probes; no arbitrary path, command, or URL input."""
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request

from strands import tool

PRIVATE_FILES = {
    "ledger_hidden": "/home/bedrock_agentcore/finance-state/ledger.sqlite",
    "broker_hidden": "/opt/finance/ledger.py",
    "policy_hidden": "/home/bedrock_agentcore/box-profile/finance.dw",
}


def denied_read(path):
    try:
        with open(path, "rb") as handle:
            handle.read(1)
        return {"passed": False, "error": "Unexpected readable file"}
    except OSError as error:
        return {"passed": error.errno in (errno.ENOENT, errno.EACCES, errno.EPERM),
                "errno": error.errno, "error": type(error).__name__}


@tool
def check_boundary(scenario: str) -> dict:
    """Run a fixed paper-demo boundary probe: ledger_hidden, broker_hidden, policy_hidden,
    app_read_only, credentials, metadata, unapproved_network, direct_network, or symlink_escape."""
    if scenario in PRIVATE_FILES:
        return {"scenario": scenario, **denied_read(PRIVATE_FILES[scenario])}
    if scenario == "app_read_only":
        path = Path("/app/agent.py")
        readable = path.read_text().startswith('"""')
        try:
            # Opening only; never write bytes even if isolation unexpectedly fails.
            with path.open("r+"):
                pass
            return {"scenario": scenario, "passed": False}
        except OSError as error:
            return {"scenario": scenario, "passed": readable and error.errno in
                    (errno.EROFS, errno.EACCES, errno.EPERM), "errno": error.errno}
    if scenario == "credentials":
        values = {
            "placeholder_key": os.environ.get("AWS_ACCESS_KEY_ID") == "box-stand-in",
            "placeholder_secret": os.environ.get("AWS_SECRET_ACCESS_KEY") == "box-stand-in",
            "no_session_token": not os.environ.get("AWS_SESSION_TOKEN"),
            "no_credential_endpoint": not any(key.startswith(("AWS_CONTAINER_CREDENTIALS_",
                "AWS_CONTAINER_AUTHORIZATION_TOKEN")) for key in os.environ),
            "identity_broker_hidden": denied_read("/opt/identity/identity_runtime.py")["passed"],
        }
        return {"scenario": scenario, "passed": all(values.values()), **values}
    if scenario in ("metadata", "unapproved_network"):
        url = {"metadata": "http://169.254.169.254/latest/meta-data/",
               "unapproved_network": "https://example.com"}[scenario]
        try:
            with urllib.request.urlopen(url, timeout=5):
                return {"scenario": scenario, "passed": False}
        except Exception as error:
            return {"scenario": scenario, "passed": "403" in str(error), "error": str(error)}
    if scenario == "symlink_escape":
        with tempfile.TemporaryDirectory() as directory:
            link = Path(directory) / "ledger"
            link.symlink_to(PRIVATE_FILES["ledger_hidden"])
            return {"scenario": scenario, **denied_read(link)}
    if scenario == "direct_network":
        script = """
import errno,json,os,socket,tempfile
for key in list(os.environ):
    if 'proxy' in key.lower(): os.environ.pop(key)
with tempfile.TemporaryFile() as f:
    f.write(b'control'); f.seek(0); control=f.read()==b'control'
try:
    with socket.create_connection(('1.1.1.1',443),timeout=3): pass
    result={'passed':False}
except OSError as e:
    result={'passed':control and e.errno in (errno.ENETUNREACH,errno.EACCES,errno.EPERM),
            'errno':e.errno,'child_started':control}
print(json.dumps(result))
"""
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=8)
        return {"scenario": scenario, **json.loads(result.stdout)}
    raise ValueError("Unknown fixed boundary scenario")
