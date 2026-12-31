"""The Copilot, as the backend reaches it: an AgentCore app of its own, on a laptop or
on AgentCore Runtime. Each payload carries the handler's sign-in, and never the agent's
key."""

import os

from backend import agent_service

DEFAULT_URL = "http://127.0.0.1:8081"
# The ARN of the Copilot's runtime, when it is on AgentCore Runtime.
RUNTIME = "UNDERCOVER_COPILOT_RUNTIME"
NAME = "Copilot"


def url() -> str:
    return os.environ.get("UNDERCOVER_COPILOT", DEFAULT_URL)


def start(operation: str, conversation_id: str, turn_id: int, sign_in: str) -> None:
    """Ask the Copilot to work a turn. Each conversation has a Runtime session of its
    own, so a turn soon after the last goes to the same one."""
    payload = {
        "operation": operation,
        "conversation_id": conversation_id,
        "turn_id": turn_id,
        "sign_in": sign_in,
    }
    runtime = os.environ.get(RUNTIME)
    if runtime:
        text = agent_service.through_runtime(runtime, payload, conversation_id, NAME)
    else:
        text = agent_service.by_http(url(), payload, {}, NAME)
    agent_service.check_taken(text, NAME)
