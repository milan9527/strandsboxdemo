"""Transparent stdio-to-HTTP MCP adapter, running on Box's trusted tool side."""
import json
import os
from pathlib import Path
import sys
from mcp_transport import RemoteMCP


def main():
    remote = RemoteMCP(json.loads(Path(os.environ.get(
        "TRADING_CONNECTION_FILE", "/home/bedrock_agentcore/remote-connection/mcp.json")).read_text()))
    try:
        for line in sys.stdin:
            message = json.loads(line)
            try:
                response = remote.request(message)
            except Exception as error:
                # Keep credentials and request contents out of diagnostics.
                print("Remote MCP transport exception: " + type(error).__name__, file=sys.stderr, flush=True)
                if "id" not in message:
                    continue
                response = {"jsonrpc": "2.0", "id": message["id"],
                            "error": {"code": -32000, "message": "Remote MCP transport failed: " + type(error).__name__}}
            if response is not None:
                print(json.dumps(response), flush=True)
    finally:
        remote.close()


if __name__ == "__main__":
    main()
