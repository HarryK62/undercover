"""The context layer's lookups for the Copilot, over MCP: through the AgentCore Gateway
when its address is set, and otherwise straight to the context layer. On the Gateway
the app's tools act as the agent, so the Copilot takes only the context layer's."""

import asyncio
import os
from collections.abc import Coroutine, Generator
from functools import cache
from typing import Any

import httpx
from langchain_core.tools import BaseTool, StructuredTool, ToolException
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.sessions import StreamableHttpConnection
from mcp.shared.exceptions import McpError

from agent import direct, gateway, mcp_client
from agent.api import Refused

PREFIX = f"{gateway.CONTEXT}___"


class SignedEachTime(httpx.Auth):
    """Signs each request with the AWS credentials of the moment, as the client is kept
    for longer than they last."""

    requires_request_body = True

    def auth_flow(
        self, request: httpx.Request
    ) -> Generator[httpx.Request, httpx.Response, None]:
        yield from gateway.Signed().auth_flow(request)


def connection() -> StreamableHttpConnection:
    url = os.environ.get(gateway.URL)
    if url:
        return {"transport": "streamable_http", "url": url, "auth": SignedEachTime()}
    url = os.environ.get(direct.CONTEXT_URL) or direct.LOCAL_CONTEXT
    return {"transport": "streamable_http", "url": url}


def wait_for[T](work: Coroutine[Any, Any, T]) -> T:
    """Do some of the client's work, which is all async, on an event loop of its own."""
    try:
        return asyncio.run(work, loop_factory=asyncio.new_event_loop)
    except BaseExceptionGroup as group:
        raise mcp_client.only_error(group) from group


def text_of(content: Any) -> str:
    """The text of a tool's answer, which comes as a list of blocks."""
    if isinstance(content, str):
        return content
    return "".join(block["text"] for block in content if block["type"] == "text")


def synchronous(tool: BaseTool) -> BaseTool:
    """A lookup under its own name, whichever route it is on, for synchronous code."""

    def look_up(**arguments: Any) -> str:
        try:
            return text_of(wait_for(tool.ainvoke(arguments)))
        except (ToolException, McpError) as error:
            raise Refused(str(error)) from error

    return StructuredTool(
        name=tool.name.removeprefix(PREFIX),
        description=tool.description,
        args_schema=tool.tool_call_schema,
        func=look_up,
    )


@cache
def lookups() -> list[BaseTool]:
    """The context layer's tools, listed once in a process. A failure isn't kept."""
    client = MultiServerMCPClient({"context": connection()}, handle_tool_errors=False)
    found = wait_for(client.get_tools())
    if os.environ.get(gateway.URL):
        found = [tool for tool in found if tool.name.startswith(PREFIX)]
    return [synchronous(tool) for tool in found]
