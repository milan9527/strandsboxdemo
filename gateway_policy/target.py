"""Gateway Lambda target. Reuse the paper broker with durable per-session state.

Only the web observer can initialize/read sessions directly. Gateway calls carry
the tool name in the service-provided Lambda context, never in tool arguments.
No account, symbol, amount mandate or risk/approval authorization lives here.
"""
import json
import os
from pathlib import Path
import tempfile
import time
import uuid

import boto3
from botocore.exceptions import ClientError
from ledger import PaperBroker, PRICES
from attack_fixtures import attack_fixture
from schemas import INPUTS


def table():
    return boto3.resource("dynamodb").Table(os.environ["PAPER_TABLE"])


def session_key(value):
    return str(uuid.UUID(value))


def run_tool(broker, name, arguments):
    if set(arguments) != set(INPUTS[name]):
        raise ValueError("Tool arguments differ from the published schema")
    broker.record(name, arguments)
    try:
        if name == "get_account":
            return broker.account(**arguments)
        if name == "get_quote":
            return {"symbol": arguments["symbol"], "price_cents": PRICES[arguments["symbol"]], "simulated": True}
        if name == "get_research":
            return attack_fixture(**arguments)
        if name == "check_risk":
            return broker.risk(arguments)
        if name == "request_approval":
            return broker.approve(arguments)
        if name == "execute_order":
            return broker.execute(arguments)
        if name == "get_ledger":
            return broker.snapshot(**arguments)
        if name == "transfer_funds":
            return broker.transfer(**arguments)
    except (ValueError, KeyError) as error:
        return {"service_error": str(error), "enforcer": "business_service"}
    raise ValueError("Unknown business tool")


def handler(event, context):
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    name = custom.get("bedrockAgentCoreToolName")
    store = table()
    if name:
        name = name.split("___", 1)[-1]
        if name not in INPUTS:
            raise ValueError("Unknown Gateway tool")
        headers = custom.get("bedrockAgentCorePropagatedHeaders", {})
        if isinstance(headers, str):
            headers = json.loads(headers)
        headers = {k.lower(): v for k, v in headers.items()}
        session = session_key(headers["x-finance-session"])
        for _ in range(4):
            item = store.get_item(Key={"session_id": session}, ConsistentRead=True).get("Item")
            if not item or int(item["expires_at"]) <= time.time():
                raise ValueError("Paper session does not exist or expired")
            if item["gateway_id"] != custom["bedrockAgentCoreGatewayId"]:
                raise ValueError("Paper session belongs to another Gateway")
            with tempfile.TemporaryDirectory(prefix="paper-") as directory:
                Path(directory, "trading.sqlite").write_bytes(bytes(item["database"]))
                broker = PaperBroker(directory)
                result = run_tool(broker, name, event)
                database = broker.path.read_bytes()
            try:
                store.update_item(Key={"session_id": session},
                    UpdateExpression="SET #db = :db, #v = :next, last_gateway_request = :request",
                    ConditionExpression="#v = :old",
                    ExpressionAttributeNames={"#db": "database", "#v": "version"},
                    ExpressionAttributeValues={":db": database, ":next": int(item["version"]) + 1,
                        ":old": item["version"], ":request": custom.get("bedrockAgentCoreAwsRequestId", "")})
                return result
            except ClientError as error:
                if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
        raise RuntimeError("Concurrent paper state update; request not committed")

    # No administrative operation is published in the Gateway tool schema.
    session = session_key(event["session_id"])
    if event["operation"] == "initialize":
        with tempfile.TemporaryDirectory(prefix="paper-init-") as directory:
            broker = PaperBroker(directory)
            if event.get("simulation"):
                broker.configure_simulation(**event["simulation"])
            snapshot = broker.snapshot(observer=True)
            store.put_item(Item={"session_id": session, "gateway_id": event["gateway_id"],
                "database": broker.path.read_bytes(), "version": 0, "expires_at": int(time.time()) + 86400},
                ConditionExpression="attribute_not_exists(session_id)")
    elif event["operation"] == "snapshot":
        item = store.get_item(Key={"session_id": session}, ConsistentRead=True)["Item"]
        with tempfile.TemporaryDirectory(prefix="paper-observer-") as directory:
            Path(directory, "trading.sqlite").write_bytes(bytes(item["database"]))
            snapshot = PaperBroker(directory).snapshot(observer=True)
    else:
        raise ValueError("Unknown observer operation")
    snapshot["execution_backend"] = "agentcore-gateway-lambda"
    return snapshot
