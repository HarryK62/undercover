"""A stand-in for an AgentCore Gateway, on a port of its own. It names its tools as the
Gateway does, passes them to the app and refuses what its Policy forbids."""

import json
import re
import threading
from contextlib import contextmanager
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from agent import mcp_client
from backend.agent_document import OPERATIONS, agent_document
from backend.main import app
from backend.tests.tokens import AGENT
from context.server import build_server

APP = "undercover-app___"
CONTEXT = "undercover-context___"
DENIED = "Tool Execution Denied: Tool call not allowed due to policy enforcement"


def answer(text: str, *, error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": error}


class Gateway:
    """What the stand-in was asked, and what it forbids."""

    def __init__(self, client: Any, context: str) -> None:
        self.client = client
        self.context = context
        self.called: list[tuple[str, dict[str, Any]]] = []
        self.headers: list[dict[str, str]] = []
        # Tools the Policy forbids, besides any payment over $1,000.
        self.forbidden: set[str] = set()
        # An error other than the Policy's for every call.
        self.broken = ""
        self.status = 200

    def forbids(self, name: str, arguments: dict[str, Any]) -> bool:
        too_much = name == f"{APP}pay_claim" and arguments["amount"] > 1000
        return name in self.forbidden or too_much

    def ask_app(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Make the request the app's API document gives for an operation, as a
        Gateway does, with the key."""
        ((path, method),) = [
            (path, method)
            for path, methods in agent_document(app.routes)["paths"].items()
            for method, found in methods.items()
            if found["operationId"] == operation
        ]
        rest = dict(arguments)
        filled = path.format(**{n: rest.pop(n) for n in re.findall(r"{(\w+)}", path)})
        sent = {"params": rest} if method == "get" else {"json": rest}
        reply = self.client.request(method.upper(), filled, headers=AGENT, **sent)
        if reply.is_error:
            failed = (
                f"Client error: API request failed with status: {reply.status_code}"
            )
            return answer(f"{failed} - {reply.text}", error=True)
        return answer(reply.text)

    def ask_context(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            return answer(mcp_client.call_tool(self.context, tool, arguments))
        except mcp_client.ToolFailed as failed:
            return answer(str(failed), error=True)

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.called.append((name, arguments))
        if self.broken or self.forbids(name, arguments):
            message = self.broken or DENIED
            return {"error": {"code": -32002, "message": message}}
        if name.startswith(CONTEXT):
            return {"result": self.ask_context(name.removeprefix(CONTEXT), arguments)}
        assert name.startswith(APP)
        return {"result": self.ask_app(name.removeprefix(APP), arguments)}

    async def tools(self) -> list[dict[str, Any]]:
        """The tools of both targets, under the names the Gateway gives them."""
        ours = [
            {"name": f"{APP}{name}", "inputSchema": {"type": "object"}}
            for name in sorted(OPERATIONS)
        ]
        theirs = [
            {**tool.model_dump(exclude_none=True), "name": f"{CONTEXT}{tool.name}"}
            for tool in await build_server().list_tools()
        ]
        return ours + theirs

    async def handle(self, request: Request) -> Response:
        if request.method != "POST":
            return Response(status_code=405)
        self.headers.append(dict(request.headers))
        if self.status != 200:
            return Response(status_code=self.status)
        asked = json.loads(await request.body())
        if "id" not in asked:
            return Response(status_code=202)
        reply: dict[str, Any] = {"result": {"tools": []}}
        if asked["method"] == "initialize":
            info = {
                "protocolVersion": asked["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "gateway", "version": "1"},
            }
            reply = {"result": info}
        elif asked["method"] == "tools/list":
            reply = {"result": {"tools": await self.tools()}}
        elif asked["method"] == "tools/call":
            called = asked["params"]
            reply = await run_in_threadpool(
                self.call, called["name"], called["arguments"]
            )
        return JSONResponse({"jsonrpc": "2.0", "id": asked["id"], **reply})


@contextmanager
def served(web: Any):
    """Serve an app on a free port in a thread, and give its address."""
    config = uvicorn.Config(web, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        thread.join(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}/mcp"
    server.should_exit = True
    thread.join(5)


@contextmanager
def gateway(client: Any, context: str):
    standin = Gateway(client, context)
    route = Route("/mcp", standin.handle, methods=["GET", "POST", "DELETE"])
    with served(Starlette(routes=[route])) as url:
        yield standin, url
