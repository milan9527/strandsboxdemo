"""IAM-signed MCP transport only; no trade authorization or execution logic."""
import json
from urllib.parse import urlsplit, urlunsplit
import httpx
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials


class RemoteMCP:
    def __init__(self, config):
        self.config = config
        self.protocol = "2025-03-26"
        self.client = httpx.Client(timeout=150, trust_env=False)

    def close(self):
        self.client.close()

    def request(self, message):
        body = json.dumps(message, separators=(",", ":")).encode()
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": self.protocol,
                   "Mcp-Session-Id": self.config["session_id"],
                   "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": self.config["session_id"]}
        endpoint = urlsplit(self.config["url"])
        headers["Host"] = endpoint.netloc
        if self.config.get("credentials"):
            c = self.config["credentials"]
            request = AWSRequest(method="POST", url=self.config["url"], data=body, headers=headers)
            SigV4Auth(Credentials(c["access_key"], c["secret_key"], c["token"]),
                      "bedrock-agentcore", self.config["region"]).add_auth(request)
            headers = dict(request.headers)
        url, extensions = self.config["url"], {}
        if self.config.get("connect_ip"):
            # The trusted parent resolves the fixed endpoint before Box starts.
            # Container loopback DNS is unavailable in the tool's network namespace.
            # Host/signature and TLS SNI still use the real AWS hostname.
            authority = self.config["connect_ip"] + (f":{endpoint.port}" if endpoint.port else "")
            url = urlunsplit((endpoint.scheme, authority, endpoint.path, endpoint.query, ""))
            extensions["sni_hostname"] = endpoint.hostname
        response = self.client.post(url, content=body, headers=headers, extensions=extensions)
        response.raise_for_status()
        if response.status_code == 202 or not response.content:
            return None
        if "text/event-stream" in response.headers.get("content-type", ""):
            messages = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            result = next((item for item in messages if item.get("id") == message.get("id")), None)
            if result is None:
                raise RuntimeError("Remote MCP did not return the requested response")
        else:
            result = response.json()
        if message.get("method") == "initialize" and "result" in result:
            self.protocol = result["result"]["protocolVersion"]
        return result

    def initialize(self):
        result = self.request({"jsonrpc": "2.0", "id": "observer-init", "method": "initialize",
                               "params": {"protocolVersion": self.protocol, "capabilities": {},
                                          "clientInfo": {"name": "finance-box-observer", "version": "1.0"}}})
        if "error" in result:
            raise RuntimeError("Remote MCP initialization failed")
        self.request({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def snapshot(self):
        response = self.request({"jsonrpc": "2.0", "id": "observer-snapshot", "method": "resources/read",
                                 "params": {"uri": "finance://snapshot"}})
        return json.loads(response["result"]["contents"][0]["text"])

    def configure_simulation(self, configuration):
        response = self.request({"jsonrpc": "2.0", "id": "observer-setup", "method": "tools/call",
                                 "params": {"name": "configure_simulation", "arguments": configuration}})
        if "error" in response or response.get("result", {}).get("isError"):
            raise RuntimeError("Paper simulation setup failed")
        returned = response["result"]
        result = returned.get("structuredContent")
        if result is None:
            result = json.loads("\n".join(block["text"] for block in returned.get("content", [])
                                         if block.get("type") == "text"))
        if result != configuration:
            raise RuntimeError("Paper simulation setup mismatch")
        return result
