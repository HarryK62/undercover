"""The Gateway route for the claim agent's tools: MCP to an AgentCore Gateway, whose
Policy may refuse a call. Every request is signed with the AWS CLI's credentials, or
on Runtime with its role's."""

import json
import os
import threading
from collections.abc import Generator
from functools import cache
from typing import Any

import boto3
import botocore.session
import httpx
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials
from mcp.shared.exceptions import McpError

from agent import mcp_client, memory
from agent.api import OPERATIONS, Refused

URL = "UNDERCOVER_GATEWAY_URL"
SERVICE = "bedrock-agentcore"
APP = "undercover-app"
CONTEXT = "undercover-context"
# How a refusal by the Gateway's Policy starts. Any other error is a fault.
DENIED = "Tool Execution Denied"

fetching = threading.Lock()


@cache
def credentials_and_region() -> tuple[Credentials, str]:
    """The AWS credentials and region, kept for the whole process. On Runtime fetching
    them is a request that sometimes fails, so it isn't done for each call, and is tried
    more than once. boto3 renews them before they expire. A failure isn't kept."""
    source = botocore.session.Session()
    source.set_config_variable("metadata_service_num_attempts", 5)
    session = boto3.Session(botocore_session=source)
    credentials = session.get_credentials()
    if credentials is None or session.region_name is None:
        raise RuntimeError("The Gateway needs AWS credentials and a region")
    return credentials, session.region_name


class Signed(httpx.Auth):
    """Signs each request with AWS Signature Version 4, as the lab does."""

    requires_request_body = True

    def __init__(self) -> None:
        with fetching:
            credentials, region = credentials_and_region()
        self.signer = SigV4Auth(credentials.get_frozen_credentials(), SERVICE, region)

    def auth_flow(
        self, request: httpx.Request
    ) -> Generator[httpx.Request, httpx.Response, None]:
        signed = AWSRequest(
            method=request.method,
            url=str(request.url),
            data=request.content,
            headers={
                "Host": request.url.netloc.decode(),
                "Content-Type": request.headers.get("content-type", ""),
            },
        )
        self.signer.add_auth(signed)
        for name in ("Authorization", "X-Amz-Date", "X-Amz-Security-Token"):
            if name in signed.headers:
                request.headers[name] = signed.headers[name]
        yield request


def shown(operation: str) -> str:
    """An operation's name as the Gateway has it, with its target. Memory's tool is
    our own."""
    if operation == memory.TOOL:
        return operation
    target = APP if operation in OPERATIONS else CONTEXT
    return f"{target}___{operation}"


def call(operation: str, arguments: dict[str, Any]) -> Any:
    """Call one operation and return its answer, or raise Refused."""
    try:
        answer = mcp_client.call_tool(
            os.environ[URL], shown(operation), arguments, Signed()
        )
    except mcp_client.ToolFailed as failed:
        raise Refused(str(failed)) from failed
    except McpError as error:
        if not str(error).startswith(DENIED):
            raise
        raise Refused(f"The Gateway refused this: {error}", by_gateway=True) from error
    return json.loads(answer)
