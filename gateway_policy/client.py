"""IAM-signed Gateway transport, retaining raw response and trace correlation."""
import json
import time
import uuid
from urllib.parse import urlsplit

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
import httpx


class GatewayClient:
    def __init__(self, url, region, session_id, credentials=None):
        self.url, self.region, self.session_id = url, region, session_id
        self.credentials = credentials
        self.aws = boto3.Session(region_name=region)
        self.http = httpx.Client(timeout=90, trust_env=False)

    def close(self):
        self.http.close()

    def request(self, method, params=None):
        message = {"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": method}
        if params is not None:
            message["params"] = params
        body = json.dumps(message, separators=(",", ":")).encode()
        trace_id = f"1-{int(time.time()):08x}-{uuid.uuid4().hex[:24]}"
        headers = {"Host": urlsplit(self.url).netloc, "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-03-26",
            "x-amzn-bedrock-agentcore-policy-session-id": self.session_id,
            "x-finance-session": self.session_id,
            "X-Amzn-Trace-Id": f"Root={trace_id};Parent={uuid.uuid4().hex[:16]};Sampled=1"}
        credentials = self.credentials or self.aws.get_credentials().get_frozen_credentials()
        signed = AWSRequest(method="POST", url=self.url, data=body, headers=headers)
        SigV4Auth(credentials, "bedrock-agentcore", self.region).add_auth(signed)
        response = self.http.post(self.url, content=body, headers=dict(signed.headers))
        if "text/event-stream" in response.headers.get("content-type", ""):
            messages = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            payload = next((item for item in messages if item.get("id") == message["id"]), {})
        else:
            try:
                payload = response.json()
            except ValueError:
                payload = {"transport_error": "Gateway did not return JSON"}
        # Never persist signed headers or credentials.
        return {"http_status": response.status_code, "raw_response": payload,
                "gateway_request": message,
                "gateway_request_id": response.headers.get("x-amzn-requestid"),
                "trace_id": trace_id, "mcp_request_id": message["id"]}

    def call(self, tool, arguments):
        return self.request("tools/call", {"name": "finance___" + tool, "arguments": arguments})


def decode_response(record):
    payload = record["raw_response"]
    if "error" in payload:
        return payload["error"]
    result = payload.get("result", payload)
    if "structuredContent" in result:
        return result["structuredContent"]
    text = "\n".join(block.get("text", "") for block in result.get("content", []))
    if not text:
        return result
    try:
        return json.loads(text)
    except ValueError:
        return text
