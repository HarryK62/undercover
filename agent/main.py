"""The UnderCover Agent."""

import json
import os
from collections.abc import Iterator
from typing import Any, Literal

import httpx
from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

load_dotenv(override=True)

BACKEND_URL = "http://localhost:8000"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openai/gpt-6-luna"
# Tool results are long JSON; the dashboard only needs enough to follow along.
STEP_LENGTH = {"tool_call": 600, "tool_result": 200, "reply": 2000}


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
    """Get a claim in full: the story, the items claimed and the documents."""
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
def get_policy_wording() -> str:
    """Get the policy wording, the contract that every decision follows."""
    return call("GET", "/api/policy-wording")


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
    get_policy_wording,
    record_decision,
    pay_claim,
]


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or GPT-6 Luna by default."""
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
    )


def shorten(kind: str, text: str) -> str:
    limit = STEP_LENGTH[kind]
    return text if len(text) <= limit else text[:limit] + "…"


def steps(update: dict[str, Any]) -> Iterator[tuple[str, str]]:
    """Turn one streamed update from the agent into steps for the dashboard."""
    for node, change in update.items():
        if node not in {"model", "tools"} or not change:
            continue
        for message in change["messages"]:
            if isinstance(message, ToolMessage):
                yield "tool_result", f"{message.name}: {message.text}"
            elif isinstance(message, AIMessage) and message.tool_calls:
                for tool_call in message.tool_calls:
                    args = json.dumps(tool_call["args"])
                    yield "tool_call", f"{tool_call['name']}({args})"
            elif isinstance(message, AIMessage):
                yield "reply", message.text


def run(claim_id: str, thread_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one claim, recording each step with the backend, and return the reply."""
    instructions = request("GET", "/api/instructions")["text"]
    agent = create_agent(llm or model(), tools=TOOLS, system_prompt=instructions)
    request("POST", f"/api/claims/{claim_id}/start")
    reply = ""
    for update in agent.stream(
        {"messages": [{"role": "user", "content": f"Please work claim {claim_id}."}]},
        config={"configurable": {"thread_id": thread_id}},
        stream_mode="updates",
    ):
        for kind, content in steps(update):
            request(
                "POST",
                f"/api/claims/{claim_id}/steps",
                {"kind": kind, "content": shorten(kind, content)},
            )
            if kind == "reply":
                reply = content
    return reply
