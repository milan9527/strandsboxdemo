"""The client launches only Box's finance-mcp alias, never the backend path."""
from functools import lru_cache
import json

from mcp import StdioServerParameters, stdio_client
from strands.tools.mcp import MCPClient


@lru_cache(maxsize=1)
def get_client():
    client = MCPClient(lambda: stdio_client(StdioServerParameters(command="finance-mcp")))
    client.start()
    client.list_tools_sync()  # Accept the catalog before any tool call.
    return client


def content(result):
    structured = result.get("structuredContent")
    if structured is not None:
        return structured
    blocks = result.get("content", [])
    if len(blocks) == 1 and "json" in blocks[0]:
        return blocks[0]["json"]
    text = "\n".join(block.get("text", "") for block in blocks)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text
