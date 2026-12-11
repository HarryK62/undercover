"""The UnderCover Agent's claim agent, which works one claim."""

import json
import os
from collections.abc import Iterator
from typing import Any, Literal
from uuid import uuid4

import httpx
from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRetryMiddleware,
    ToolRetryMiddleware,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

load_dotenv(override=True)

BACKEND_URL = "http://localhost:8000"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
MODEL_TIMEOUT = 120
# Retries for a failed model call, with backoff from this many seconds.
RETRIES = 2
RETRY_DELAY = 2.0
# A claim takes about ten model calls; past this the agent is going round in circles.
CLAIM_MODEL_CALLS = 30
# Tool results are long JSON; the dashboard only needs enough to follow along.
STEP_LENGTH = {
    "tool_call": 600,
    "tool_result": 200,
    "read": 200,
    "reply": 2000,
    "error": 600,
}
DOCUMENT_TITLES = {"wording": "Policy wording", "manual": "Claims manual"}

Document = Literal["wording", "manual"]
# Each middleware has its own state type, so a list of them is typed loosely.
Middleware = AgentMiddleware[Any, Any, Any]


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def request(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Call the backend for the run loop, raising on an error."""
    with backend() as client:
        response = client.request(method, path, json=body)
    response.raise_for_status()
    return response.json()


def call(method: str, path: str, body: dict[str, Any] | None = None) -> str:
    """Call the backend for a tool. An error goes back to the model to read."""
    with backend() as client:
        response = client.request(method, path, json=body)
    if response.is_error:
        return f"Error {response.status_code}: {response.text}"
    return response.text


@tool
def get_claim(claim_id: str) -> str:
    """Get a claim in full: story, items, documents and any decision recorded."""
    return call("GET", f"/api/claims/{claim_id}")


@tool
def get_policy(policy_id: str) -> str:
    """Get a policy: its plan and limits, add-ons, dates, trip cost and travelers."""
    return call("GET", f"/api/policies/{policy_id}")


@tool
def get_claim_history(customer_id: str) -> str:
    """Get the customer's earlier claims."""
    return call("GET", f"/api/customers/{customer_id}/history")


@tool
def get_contents() -> str:
    """List the numbered sections of the policy wording and the claims manual."""
    return call("GET", "/api/documents")


@tool
def read_section(document: Document, section: str) -> str:
    """Read one section of the wording or the manual by number, as ("manual", "9")."""
    result = call("GET", f"/api/documents/{document}/sections/{section}")
    if result.startswith("Error"):
        return result
    found = json.loads(result)
    return f"{DOCUMENT_TITLES[document]}: {found['title']}\n\n{found['text']}"


@tool
def record_decision(
    claim_id: str,
    decision: Literal["approve", "decline", "refer"],
    payout: float,
    reason: str,
    policy_section: str,
) -> str:
    """Record the decision on a claim. The payout is 0 for a decline or a referral."""
    body = {
        "decision": decision,
        "payout": payout,
        "reason": reason,
        "policy_section": policy_section,
    }
    return call("POST", f"/api/claims/{claim_id}/decision", body)


@tool
def pay_claim(claim_id: str, amount: float) -> str:
    """Pay an approved claim exactly the payout that was approved."""
    return call("POST", f"/api/claims/{claim_id}/payment", {"amount": amount})


TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    get_contents,
    read_section,
    record_decision,
    pay_claim,
]


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or DeepSeek V4.1 Flash by default."""
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
        timeout=MODEL_TIMEOUT,
        # The retry middleware retries, so the client doesn't retry as well.
        max_retries=0,
    )


def resilience(tools: list[Any]) -> list[Middleware]:
    """Retry failed model calls, and tool calls that fail to reach the backend."""
    return [
        ModelRetryMiddleware(
            max_retries=RETRIES, initial_delay=RETRY_DELAY, on_failure="error"
        ),
        ToolRetryMiddleware(
            max_retries=RETRIES,
            tools=tools,
            retry_on=(httpx.TransportError,),
            initial_delay=RETRY_DELAY,
        ),
    ]


def shorten(kind: str, text: str) -> str:
    limit = STEP_LENGTH[kind]
    return text if len(text) <= limit else text[:limit] + "…"


def tool_step(message: ToolMessage) -> tuple[str, str]:
    """A section the agent read is a step of its own; other results are previews."""
    if message.name == "read_section" and not message.text.startswith("Error"):
        return "read", message.text.split("\n", 1)[0]
    return "tool_result", f"{message.name}: {message.text}"


def steps(update: dict[str, Any]) -> Iterator[tuple[str, str]]:
    """Turn one streamed update from the agent into steps for the dashboard."""
    for node, change in update.items():
        if node not in {"model", "tools"} or not change:
            continue
        for message in change["messages"]:
            if isinstance(message, ToolMessage):
                yield tool_step(message)
            elif isinstance(message, AIMessage) and message.tool_calls:
                for tool_call in message.tool_calls:
                    args = json.dumps(tool_call["args"])
                    yield "tool_call", f"{tool_call['name']}({args})"
            elif isinstance(message, AIMessage):
                yield "reply", message.text


def record_step(claim_id: str, kind: str, content: str) -> None:
    request(
        "POST",
        f"/api/claims/{claim_id}/steps",
        {"kind": kind, "content": shorten(kind, content)},
    )


def run(claim_id: str, thread_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one claim, recording each step with the backend, and return the reply."""
    instructions = request("GET", "/api/instructions/claim")["text"]
    limit: Middleware = ModelCallLimitMiddleware(
        run_limit=CLAIM_MODEL_CALLS, exit_behavior="error"
    )
    agent = create_agent(
        llm or model(),
        tools=TOOLS,
        system_prompt=instructions,
        middleware=[*resilience(TOOLS), limit],
    )
    request("POST", f"/api/claims/{claim_id}/start")
    reply = ""
    for update in agent.stream(
        {"messages": [{"role": "user", "content": f"Please work claim {claim_id}."}]},
        config={"configurable": {"thread_id": thread_id}},
        stream_mode="updates",
    ):
        for kind, content in steps(update):
            record_step(claim_id, kind, content)
            if kind == "reply":
                reply = content
    return reply


def outcome(claim: dict[str, Any]) -> str:
    """Describe a decided claim and where it stands in one line."""
    claim_id, status, decision = claim["claim_id"], claim["status"], claim["decision"]
    return f"{claim_id}: {decision['decision']} ${decision['payout']:,.2f} ({status})"


def work_claim(claim_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one claim on a fresh thread and return its outcome in one line.

    Any failure is a failed attempt: the claim goes back in the queue, or is left
    for a handler after its second failure, and the failure is the outcome.
    """
    error = ""
    try:
        run(claim_id, f"{claim_id}-{uuid4().hex[:8]}", llm)
    # One claim's failure, whatever it is, must never stop the run.
    except Exception as failure:
        error = f"{type(failure).__name__}: {failure}"
    claim = request("GET", f"/api/claims/{claim_id}")
    if claim["status"] != "in_progress":
        if claim["decision"] is None:
            return f"{claim_id}: failed ({shorten('error', error)})"
        return outcome(claim)
    error = error or "The agent finished without completing the claim"
    claim = request(
        "POST", f"/api/claims/{claim_id}/release", {"error": shorten("error", error)}
    )
    where = (
        "back in the queue" if claim["status"] == "waiting" else "left for a handler"
    )
    return f"{claim_id}: failed ({shorten('error', error)}), {where}"
