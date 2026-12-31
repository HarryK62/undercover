"""The agent, as the backend reaches it: by HTTP on a laptop or a host of its own, or on
AgentCore Runtime. Each request is a payload that names an operation. The Copilot is
reached the same two ways."""

import json
import logging
import os
import time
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
# What a message to a handler calls it.
AGENT = "agent"
# One attempt, as a second could start the same work twice, and within Lambda's 30
# seconds, with time left for our own writes.
ONCE = Config(retries={"total_max_attempts": 1}, connect_timeout=5, read_timeout=20)

# While Runtime starts or stops a session, a request to it gets this and never reaches
# the agent, so it is safe to send again, after each of these waits in seconds.
CONFLICT = "RetryableConflictException"
CONFLICT_WAITS = (0.5, 1, 1.5, 2)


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


def not_taken(why: object, who: str) -> NoReturn:
    log.warning(f"The {who} couldn't take the work: {why}")
    raise NotTaken(
        HTTPStatus.SERVICE_UNAVAILABLE,
        f"The {who} couldn't take this. Check that it's running, then try again.",
    )


def unknown(why: object, who: str) -> NoReturn:
    """The request was sent, so the work may have started."""
    log.warning(f"The {who}'s answer didn't come: {why}")
    raise HTTPException(
        HTTPStatus.GATEWAY_TIMEOUT,
        f"The {who} didn't answer in time. Reload the page to see whether it went "
        "through.",
    )


def start(operation: str, **inputs: Any) -> None:
    """Ask the agent to start some work, or raise what the handler is told: a 409 with
    the agent's reason, a 503 when it didn't take the work, or a 504 when we can't
    know. Only the first two are `NotTaken`."""
    payload = {"operation": operation, **inputs}
    runtime = os.environ.get(RUNTIME)
    if runtime:
        text = through_runtime(runtime, payload, f"undercover-{uuid4()}", AGENT)
    else:
        key = os.environ.get("UNDERCOVER_API_KEY", "")
        text = by_http(url(), payload, {"Authorization": f"Bearer {key}"}, AGENT)
    check_taken(text, AGENT)


def check_taken(text: str | bytes, who: str) -> None:
    """Read the answer to a request, and raise a refusal."""
    try:
        answer = json.loads(text)
    except ValueError as error:
        unknown(error, who)
    if "refused" in answer:
        raise NotTaken(HTTPStatus.CONFLICT, answer["refused"])


def by_http(
    address: str, payload: dict[str, Any], headers: dict[str, str], who: str
) -> str | bytes:
    try:
        response = httpx.post(
            f"{address}/invocations", json=payload, headers=headers, timeout=TIMEOUT
        )
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.UnsupportedProtocol) as e:
        not_taken(e, who)
    except httpx.HTTPError as error:
        unknown(error, who)
    if response.is_error:
        not_taken(f"{response.status_code} {response.text}", who)
    return response.content


def invoke(client: Any, **request: Any) -> Any:
    """Call a runtime, again if its session is still starting or stopping."""
    for wait in CONFLICT_WAITS:
        try:
            return client.invoke_agent_runtime(**request)
        except ClientError as error:
            if error.response["Error"]["Code"] != CONFLICT:
                raise
            time.sleep(wait)
    return client.invoke_agent_runtime(**request)


def through_runtime(
    runtime: str, payload: dict[str, Any], session_id: str, who: str
) -> str | bytes:
    """Send a payload to a runtime, in the session named, of at least 33 characters."""
    try:
        session = boto3.Session()
        client = session.client("bedrock-agentcore", config=ONCE)
        credentials = session.get_credentials()
        if credentials is None:
            not_taken("there are no AWS credentials", who)
        # Fetched here, so that failing to can't be taken for a call that was sent.
        credentials.get_frozen_credentials()
    except (BotoCoreError, ClientError) as error:
        not_taken(error, who)
    try:
        reply = invoke(
            client,
            agentRuntimeArn=runtime,
            runtimeSessionId=session_id,
            payload=json.dumps(payload),
        )
        return reply["response"].read()
    # An error answer, or a request that never got there.
    except (ClientError, NeverConnected) as error:
        not_taken(error, who)
    except (BotoCoreError, ResponseParserError) as error:
        unknown(error, who)
