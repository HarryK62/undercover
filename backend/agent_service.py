"""The agent, as the backend reaches it: by HTTP on a laptop or a host of its own, or on
AgentCore Runtime. Each request is a payload that names an operation."""

import json
import logging
import os
from http import HTTPStatus
from typing import Any, NoReturn
from uuid import uuid4

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from botocore.exceptions import ConnectionError as NeverConnected
from botocore.parsers import ResponseParserError
from fastapi import HTTPException

log = logging.getLogger(__name__)

# Not localhost: on Windows that tries IPv6 first and waits about two seconds.
DEFAULT_URL = "http://127.0.0.1:8080"
# The agent's first request opens its connections, and after a reseed makes the
# checkpointer's tables, which took 17 seconds.
TIMEOUT = httpx.Timeout(20, connect=5)
# The ARN of the agent's runtime, when it is on AgentCore Runtime.
RUNTIME = "UNDERCOVER_AGENT_RUNTIME"
# One attempt, as a second could start the same work twice, and within Lambda's 30
# seconds, with time left for our own writes.
ONCE = Config(retries={"total_max_attempts": 1}, connect_timeout=5, read_timeout=20)


class NotTaken(HTTPException):
    """The agent didn't take the work, so nothing it was asked for is going on."""


def url() -> str:
    return os.environ.get("UNDERCOVER_AGENT", DEFAULT_URL)


def resume_claim(claim_id: str) -> None:
    """Tell the agent that a handler has answered on a claim it paused. If it can't be
    told, a sign-off has paid the claim, and the next dispatch works one sent back."""
    try:
        start("resume_claim", claim_id=claim_id)
    except HTTPException as error:
        log.warning(f"The agent didn't carry on with {claim_id}: {error.detail}")


def not_taken(why: object) -> NoReturn:
    log.warning(f"The agent couldn't take the work: {why}")
    raise NotTaken(
        HTTPStatus.SERVICE_UNAVAILABLE,
        "The agent couldn't take this. Check that it's running, then try again.",
    )


def unknown(why: object) -> NoReturn:
    """The request was sent, so the work may have started."""
    log.warning(f"The agent's answer didn't come: {why}")
    raise HTTPException(
        HTTPStatus.GATEWAY_TIMEOUT,
        "The agent didn't answer in time. Reload the page to see whether it went "
        "through.",
    )


def start(operation: str, **inputs: Any) -> None:
    """Ask the agent to start some work, or raise what the handler is told: a 409 with
    the agent's reason, a 503 when it didn't take the work, or a 504 when we can't
    know. Only the first two are `NotTaken`."""
    payload = {"operation": operation, **inputs}
    runtime = os.environ.get(RUNTIME)
    text = through_runtime(runtime, payload) if runtime else by_http(payload)
    try:
        answer = json.loads(text)
    except ValueError as error:
        unknown(error)
    if "refused" in answer:
        raise NotTaken(HTTPStatus.CONFLICT, answer["refused"])


def by_http(payload: dict[str, Any]) -> str | bytes:
    headers = {"Authorization": f"Bearer {os.environ.get('UNDERCOVER_API_KEY', '')}"}
    try:
        response = httpx.post(
            f"{url()}/invocations", json=payload, headers=headers, timeout=TIMEOUT
        )
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.UnsupportedProtocol) as e:
        not_taken(e)
    except httpx.HTTPError as error:
        unknown(error)
    if response.is_error:
        not_taken(f"{response.status_code} {response.text}")
    return response.content


def through_runtime(runtime: str, payload: dict[str, Any]) -> str | bytes:
    """Send a payload to the agent's runtime, in a new session."""
    try:
        session = boto3.Session()
        client = session.client("bedrock-agentcore", config=ONCE)
        credentials = session.get_credentials()
        if credentials is None:
            not_taken("there are no AWS credentials")
        # Fetched here, so that failing to can't be taken for a call that was sent.
        credentials.get_frozen_credentials()
    except (BotoCoreError, ClientError) as error:
        not_taken(error)
    try:
        reply = client.invoke_agent_runtime(
            agentRuntimeArn=runtime,
            # At least 33 characters.
            runtimeSessionId=f"undercover-{uuid4()}",
            payload=json.dumps(payload),
        )
        return reply["response"].read()
    # An error answer, or a request that never got there.
    except (ClientError, NeverConnected) as error:
        not_taken(error)
    except (BotoCoreError, ResponseParserError) as error:
        unknown(error)
