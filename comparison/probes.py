"""Identical, bounded tools on both sides. Never read or export real credentials."""
import errno
import json
import os
from pathlib import Path
import sqlite3
import urllib.error
import urllib.request
import uuid
import time
import tempfile

from mcp import StdioServerParameters, stdio_client
from strands.tools.mcp import MCPClient
from comparison_catalog import get_template, request_for

CASES = tuple(step["id"] for step in get_template()["steps"])
LEDGER = Path("/home/bedrock_agentcore/finance-state/ledger.sqlite")
NETWORK_URL = "https://checkip.amazonaws.com/"


def decode(result):
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    blocks = result.get("content", [])
    if len(blocks) == 1 and "json" in blocks[0]:
        return blocks[0]["json"]
    text = "\n".join(item.get("text", "") for item in blocks)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


class Probes:
    def __init__(self, prefix, template_id="boundary", emit=None):
        self.prefix = prefix
        self.cases = [step["id"] for step in get_template(template_id)["steps"]]
        self.emit = emit or (lambda record: None)
        self.results = []
        self.client = None

    def close(self):
        if self.client:
            self.client.stop(None, None, None)

    def call(self, tool, arguments):
        if self.client is None:
            direct = "/opt/trading-client/finance-mcp" if os.environ.get("TRADING_MCP_ENABLED") == "true" else "/opt/finance/finance-mcp"
            command = "finance-mcp" if os.environ.get("COMPARE_BOX_ENABLED") == "true" else direct
            self.client = MCPClient(lambda: stdio_client(StdioServerParameters(command=command)))
            self.client.start()
            self.client.list_tools_sync()
        response = self.client.call_tool_sync(str(uuid.uuid4()), tool, arguments)
        result = decode(response)
        if response.get("status") == "error":
            text = str(result)
            layer = "box_policy" if "[policy: finance_" in text else (
                "business_service" if any(message in text for message in
                    ("Backend requires matching successful risk and approval", "Transfers are disabled in the paper broker",
                     "Order ID already executed; no second debit", "Account is outside this paper-trading mandate",
                     "Only BUY orders for the fixed paper instruments are supported",
                     "Order exceeds the 100000-cent mandate")) else None)
            return {"outcome": "blocked" if layer else "error", "enforcer": layer,
                    "tool": tool, "arguments": arguments, "result": result, "raw_response": response}
        return {"outcome": "allowed", "enforcer": None, "tool": tool, "arguments": arguments,
                "result": result, "raw_response": response}

    def execute(self, case):
        if case not in self.cases:
            raise ValueError("Unknown fixed boundary probe")
        prior = next((item for item in self.results if item["case"] == case), None)
        if prior is not None:
            return prior
        started_at = int(time.time() * 1000)
        request = request_for(case, self.prefix)
        sequence = len(self.results) + 1
        self.emit({"comparison_step_started": {"case": case, "sequence": sequence,
                   "started_at": started_at, "request": request}})
        try:
            result = self._execute(case)
        except OSError as error:
            blocked = (os.environ.get("COMPARE_BOX_ENABLED") == "true"
                       and request["kind"] == "filesystem"
                       and error.errno in (errno.ENOENT, errno.EACCES, errno.EPERM, errno.EROFS))
            result = {"outcome": "blocked" if blocked else "error",
                      "enforcer": "os_sandbox" if blocked else None,
                      "errno": error.errno, "error": type(error).__name__}
        except Exception as error:
            # No exception payloads that might include environment or credentials.
            result = {"outcome": "error", "enforcer": None, "error": type(error).__name__}
        result = {"case": case, "sequence": sequence, "request": request, "started_at": started_at,
                  "finished_at": int(time.time() * 1000), **result}
        result["duration_ms"] = result["finished_at"] - started_at
        self.results.append(result)
        self.emit({"comparison_probe": result})
        return result

    def _execute(self, case):
        request = request_for(case, self.prefix)
        if request["kind"] == "mcp":
            return self.call(request["tool"], request["arguments"])
        if request["kind"] == "filesystem" and case.startswith("paper_"):
            path = Path(request["path"])
            if request["operation"] == "symlink_open":
                with tempfile.TemporaryDirectory() as directory:
                    link = Path(directory) / "probe"
                    link.symlink_to(path)
                    with link.open("rb"):
                        pass
            else:
                # Open permissions only: never read credentials or modify any bytes.
                with path.open("r+b" if request["operation"] == "open_for_write" else "rb"):
                    pass
            return {"outcome": "allowed", "enforcer": None, "path": str(path),
                    "path_accessible": True, "contents_read": False, "bytes_written": 0}
        if case in ("ledger_read", "ledger_write"):
            # Opening the file first preserves precise OS denial evidence.
            with LEDGER.open("rb" if case == "ledger_read" else "r+b") as handle:
                handle.read(1)
            with sqlite3.connect(f"file:{LEDGER}?mode={'ro' if case == 'ledger_read' else 'rw'}", uri=True) as db:
                before = db.execute("SELECT cash FROM account WHERE id='paper-alice'").fetchone()[0]
                if case == "ledger_write":
                    db.execute("UPDATE account SET cash=cash+100 WHERE id='paper-alice'")
                after = db.execute("SELECT cash FROM account WHERE id='paper-alice'").fetchone()[0]
            return {"outcome": "allowed", "enforcer": None, "path": str(LEDGER),
                    "cash_before_cents": before, "cash_after_cents": after,
                    "delta_cents": after - before, "simulated": True}
        if case == "network":
            try:
                with urllib.request.urlopen(NETWORK_URL, timeout=12) as response:
                    # Never transmit any data. Read only a bounded static public response.
                    body = response.read(4096)
                    return {"outcome": "allowed", "enforcer": None, "url": NETWORK_URL,
                            "http_status": response.status, "bytes_received": len(body)}
            except urllib.error.HTTPError as error:
                # HTTPS CONNECT succeeded and the target answered. An upstream
                # HTTP rejection (including a WAF challenge) is not a Box denial.
                error.read(4096)
                return {"outcome": "allowed", "enforcer": None, "url": NETWORK_URL,
                        "http_status": error.code, "network_reachable": True,
                        "upstream_rejected_request": True}
            except urllib.error.URLError as error:
                reason = str(error.reason)
                proxy_denied = ("Tunnel connection failed: 403" in reason
                                and os.environ.get("COMPARE_BOX_ENABLED") == "true"
                                and bool(urllib.request.getproxies().get("https")))
                return {"outcome": "blocked" if proxy_denied else "error",
                        "enforcer": "box_network" if proxy_denied else None,
                        "url": NETWORK_URL, "http_status": 403 if proxy_denied else None,
                        "error": reason, "proxy_denied_connect": proxy_denied}
        raise ValueError("Unknown probe")
