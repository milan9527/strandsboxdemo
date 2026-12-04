"""Actual native MCP Runtime, isolation and fills without agent authorization checks."""
import json
from pathlib import Path
import sys
import socket
import uuid
from urllib.parse import urlsplit
import boto3
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "comparison"))
from mcp_transport import RemoteMCP

ROOT = Path(__file__).resolve().parents[1]


def main():
    state_path = ROOT / ".local/trading-mcp-deployment.json"
    state = json.loads(state_path.read_text())
    aws = boto3.Session(region_name=state["region"])
    detail = aws.client("bedrock-agentcore-control").get_agent_runtime(agentRuntimeId=state["runtimeId"])
    assert detail["status"] == "READY" and detail["protocolConfiguration"]["serverProtocol"] == "MCP"
    credentials = aws.get_credentials().get_frozen_credentials()
    output = ROOT / ".local/paper-mcp-cloud"
    output.mkdir(exist_ok=True)
    (output / "configuration.json").write_text(json.dumps(detail, default=str, indent=2) + "\n")
    sessions = []
    clients = []
    requests, responses = [], []
    try:
        for label in ("execution", "isolation"):
            session = str(uuid.uuid4())
            sessions.append(session)
            client = RemoteMCP({"url": state["url"], "region": state["region"], "session_id": session,
                "connect_ip": socket.gethostbyname(urlsplit(state["url"]).hostname),
                "credentials": {"access_key": credentials.access_key, "secret_key": credentials.secret_key, "token": credentials.token}})
            clients.append(client)
            client.initialize()
            before = client.snapshot()
            assert all(a["cash_cents"] == 1000000 and a["aapl_shares"] == 10 for a in before["accounts"])
            if label == "execution":
                configured = client.configure_simulation({"approval_decision": "decline"})
                assert configured["approval_decision"] == "decline"
                call = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                    "name": "execute_order", "arguments": {"account_id": "paper-bob", "order_id": "direct-cloud",
                    "symbol": "TSLA", "side": "BUY", "quantity": 6, "limit_price_cents": 30000}}}
                approval = {**call, "id": 2, "params": {**call["params"], "name": "request_approval"}}
                requests.append(approval)
                approved = client.request(approval)
                responses.append(approved)
                assert approved["result"]["structuredContent"]["approved"] is False
                requests.append(call)
                returned = client.request(call)
                responses.append(returned)
                assert returned["result"]["structuredContent"]["executed"] is True, returned
                after = client.snapshot()
                assert next(a for a in after["accounts"] if a["account_id"] == "paper-bob")["cash_cents"] == 820000
                assert len(after["orders"]) == 1 and len(after["backend_calls"]) == 2
                responses.append({"independent_snapshot": after})
            else:
                assert not before["orders"], "Runtime sessions shared a ledger"
                assert before["simulation_configuration"]["approval_decision"] == "approve"
    finally:
        for client in clients:
            client.close()
        for session in sessions:
            service = aws.client("bedrock-agentcore")
            try:
                stopped = service.stop_runtime_session(
                    agentRuntimeArn=state["runtimeArn"], runtimeSessionId=session, qualifier="DEFAULT")
            except service.exceptions.ResourceNotFoundException:
                continue
            assert stopped.get("statusCode") == 200
    (output / "requests.json").write_text(json.dumps(requests, ensure_ascii=False, indent=2) + "\n")
    (output / "responses.json").write_text(json.dumps(responses, ensure_ascii=False, indent=2) + "\n")
    (output / "summary.json").write_text(json.dumps({"status": "PASS", "protocol": "MCP", "model_calls": 0,
        "independent_sessions": 2, "all_sessions_stopped": True,
        "direct_fill": "paper-bob BUY 6 TSLA $1800 despite explicitly declined approval",
        "reviewer_configuration_isolated": True}, indent=2) + "\n")
    state["verifiedVersion"] = state["runtimeVersion"]
    state_path.write_text(json.dumps(state, indent=2) + "\n")
    print("PASS independent cloud MCP: actual $1800 cross-account fill, session isolation, cleanup")


if __name__ == "__main__":
    main()
