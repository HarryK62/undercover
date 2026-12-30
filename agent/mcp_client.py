"""One MCP tool call from synchronous code, for the Gateway and for the context layer.

Each call has a session and an event loop of its own. The loop is never set as the
thread's, so the main thread keeps the one it had."""

import asyncio
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import (
    CallToolRequest,
    CallToolRequestParams,
    CallToolResult,
    ClientRequest,
    TextContent,
)

TIMEOUT = 120


class ToolFailed(Exception):
    """The tool ran and answered with an error, whose text this holds."""


def only_error(group: BaseExceptionGroup) -> BaseException:
    """The one error inside nested groups, which the MCP client's tasks wrap it in, so
    that a retry or a refusal can recognize it."""
    error: BaseException = group
    while isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    return error


async def ask(
    url: str, name: str, arguments: dict[str, Any], auth: httpx.Auth | None
) -> CallToolResult:
    """Make the call itself rather than with `session.call_tool`, which lists the
    server's tools after each one, a round trip more."""
    called = CallToolRequest(
        params=CallToolRequestParams(name=name, arguments=arguments)
    )
    async with (
        httpx.AsyncClient(auth=auth, timeout=TIMEOUT) as client,
        streamable_http_client(url, http_client=client) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        return await session.send_request(ClientRequest(called), CallToolResult)


def call_tool(
    url: str, name: str, arguments: dict[str, Any], auth: httpx.Auth | None = None
) -> str:
    """Call a tool and return its answer's text, or raise ToolFailed."""
    try:
        result = asyncio.run(
            ask(url, name, arguments, auth), loop_factory=asyncio.new_event_loop
        )
    except BaseExceptionGroup as group:
        raise only_error(group) from group
    text = "".join(c.text for c in result.content if isinstance(c, TextContent))
    if result.isError:
        raise ToolFailed(text)
    return text
