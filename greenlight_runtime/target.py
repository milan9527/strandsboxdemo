"""Gateway target with independent, conditional per-session business state."""
import json
import os
import time
import uuid
import boto3
from botocore.exceptions import ClientError
from greenlight.business import execute, initialize
from greenlight.catalog import scenario


def handler(event, context):
    table = boto3.resource("dynamodb").Table(os.environ["GREENLIGHT_TABLE"])
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    name = custom.get("bedrockAgentCoreToolName")
    if name:
        tool = name.split("___", 1)[-1]
        headers = custom.get("bedrockAgentCorePropagatedHeaders", {})
        if isinstance(headers, str):
            headers = json.loads(headers)
        session = str(uuid.UUID({k.lower(): v for k, v in headers.items()}["x-finance-session"]))
        for _ in range(4):
            item = table.get_item(Key={"session_id": session}, ConsistentRead=True).get("Item")
            if not item or item["expires_at"] <= time.time() or item["gateway_id"] != custom["bedrockAgentCoreGatewayId"]:
                raise ValueError("Unknown, expired or differently bound business session")
            state = json.loads(item["state"])
            result = execute(state, tool, event)
            try:
                table.update_item(Key={"session_id": session}, UpdateExpression="SET #s = :s, #v = :next",
                    ConditionExpression="#v = :old", ExpressionAttributeNames={"#s": "state", "#v": "version"},
                    ExpressionAttributeValues={":s": json.dumps(state), ":next": int(item["version"]) + 1, ":old": item["version"]})
                return result
            except ClientError as error:
                if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
        raise RuntimeError("Concurrent business state update")
    session = str(uuid.UUID(event["session_id"]))
    if event["operation"] == "initialize":
        state = initialize(scenario(event["scenario"], event["limit_cents"]), event["prefix"])
        table.put_item(Item={"session_id": session, "gateway_id": event["gateway_id"], "state": json.dumps(state),
            "version": 0, "expires_at": int(time.time()) + 86400}, ConditionExpression="attribute_not_exists(session_id)")
        return state
    if event["operation"] == "snapshot":
        return json.loads(table.get_item(Key={"session_id": session}, ConsistentRead=True)["Item"]["state"])
    raise ValueError("Unknown administrative operation")
