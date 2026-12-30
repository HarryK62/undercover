"""The direct route for the claim agent's tools: the app itself with our key, and the
context layer over MCP, unsigned."""

import json
import os
from typing import Any

from agent import api, mcp_client

CONTEXT_URL = "UNDERCOVER_CONTEXT"
LOCAL_CONTEXT = "http://127.0.0.1:8006/mcp"


def call(operation: str, arguments: dict[str, Any]) -> Any:
    """Call one operation and return its answer, or raise Refused."""
    if operation in api.OPERATIONS:
        return getattr(api, operation)(**arguments)
    url = os.environ.get(CONTEXT_URL) or LOCAL_CONTEXT
    try:
        return json.loads(mcp_client.call_tool(url, operation, arguments))
    except mcp_client.ToolFailed as failed:
        raise api.Refused(str(failed)) from failed


def shown(operation: str) -> str:
    """An operation's name, as the claim's page shows it."""
    return operation
