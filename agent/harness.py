"""The harness: a queue agent works the run, and a claim agent works each claim."""

import json
import logging
import os
from collections.abc import Callable
from functools import partial
from typing import Any, cast

import httpx
from langchain.agents import AgentState, create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    InputAgentState,
    ModelCallLimitMiddleware,
    ModelRetryMiddleware,
    ToolCallRequest,
    ToolErrorMiddleware,
    ToolRetryMiddleware,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command
from pydantic import SecretStr

from agent import api
from agent.tools import CLAIM_TOOLS, QUEUE_TOOLS, ClaimContext, RunContext

log = logging.getLogger(__name__)

# Each middleware has its own state type, so a list of them is typed loosely.
Middleware = AgentMiddleware[Any, Any, Any]
ClaimAgent = CompiledStateGraph[Any, ClaimContext, Any, Any]
QueueAgent = CompiledStateGraph[Any, RunContext, Any, Any]

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
MODEL_TIMEOUT = 120
# Retries for a failed model call, or a backend call that fails on the network,
# with backoff from this many seconds.
RETRIES = 2
RETRY_DELAY = 2.0
# A claim takes about ten model calls; past this the agent is going round in circles.
CLAIM_MODEL_CALLS = 30
QUEUE_MODEL_CALLS = 400
# How often the queue agent is sent back to work missed claims before it may stop.
MAX_NUDGES = 3
# Tool results are long JSON; the dashboard only needs enough to follow along.
STEP_LENGTH: dict[api.StepKind, int] = {
    "tool_call": 600,
    "tool_result": 200,
    "read": 200,
    "reply": 2000,
    "error": 600,
}
NO_DECISION = "The agent finished without completing the claim"
NO_SUMMARY = "The run stopped before the agent wrote a summary."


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


def shorten(kind: api.StepKind, text: str) -> str:
    limit = STEP_LENGTH[kind]
    return text if len(text) <= limit else text[:limit] + "…"


def refusal(error: Exception, request: ToolCallRequest) -> str | None:
    """Show the model why the backend refused; let any other error stop the agent."""
    return str(error) if isinstance(error, api.Refused) else None


def resilience() -> list[Middleware]:
    """Retry failed model calls, and tool calls that fail to reach the backend, and
    give the model the backend's refusals to read."""
    return [
        ModelRetryMiddleware(
            max_retries=RETRIES, initial_delay=RETRY_DELAY, on_failure="error"
        ),
        ToolErrorMiddleware(refusal),
        ToolRetryMiddleware(
            max_retries=RETRIES,
            retry_on=(httpx.TransportError,),
            initial_delay=RETRY_DELAY,
        ),
    ]


class RecordSteps(Middleware):
    """Record each step of a claim agent's work on its claim, for the dashboard. A
    tool's artifact, such as a section it read, is recorded as its step."""

    def after_model(
        self, state: AgentState[Any], runtime: Runtime[ClaimContext]
    ) -> dict[str, Any] | None:
        claim_id = runtime.context.claim_id
        message = state["messages"][-1]
        if isinstance(message, AIMessage) and message.tool_calls:
            for call in message.tool_calls:
                record(
                    claim_id, "tool_call", f"{call['name']}({json.dumps(call['args'])})"
                )
        elif message.text:
            record(claim_id, "reply", message.text)
        return None

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        result = handler(request)
        if isinstance(result, ToolMessage):
            claim_id = cast(ClaimContext, request.runtime.context).claim_id
            kind, content = result.artifact or (
                "tool_result",
                f"{result.name}: {result.text}",
            )
            record(claim_id, kind, content)
        return result


def record(claim_id: str, kind: api.StepKind, content: str) -> None:
    api.record_step(claim_id, kind, shorten(kind, content))


def ask(text: str) -> InputAgentState:
    """Give an agent one message from the user."""
    return {"messages": [HumanMessage(text)]}


def describe(error: Exception) -> str:
    return f"{type(error).__name__}: {error}"


def outcome(claim: dict[str, Any]) -> str:
    """Describe a decided claim and where it stands in one line."""
    claim_id, status, decision = claim["claim_id"], claim["status"], claim["decision"]
    return f"{claim_id}: {decision['decision']} ${decision['payout']:,.2f} ({status})"


def traced(claim_id: str, session: str) -> RunnableConfig:
    """Trace a claim's work in Langfuse, in one session, when Langfuse is set up."""
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        return {}
    return {
        "callbacks": [CallbackHandler()],
        "run_name": claim_id,
        "metadata": {"langfuse_session_id": session, "langfuse_tags": [claim_id]},
    }


def claim_agent(llm: BaseChatModel) -> ClaimAgent:
    """Build the claim agent, which works one claim from a clean start each time."""
    limit: Middleware = ModelCallLimitMiddleware(
        run_limit=CLAIM_MODEL_CALLS, exit_behavior="error"
    )
    return create_agent(
        llm,
        tools=CLAIM_TOOLS,
        system_prompt=api.get_instructions("claim"),
        middleware=[limit, RecordSteps(), *resilience()],
        context_schema=ClaimContext,
    )


def work_claim(claim_id: str, agent: ClaimAgent) -> str:
    """Work one claim from a clean start and return its outcome in one line.

    Any failure is a failed attempt: the claim goes back in the queue, or is left
    for a handler after its second failure, and the failure is the outcome.
    """
    error = ""
    try:
        attempt = api.start_claim(claim_id)["attempts"]
        agent.invoke(
            ask(f"Please work claim {claim_id}."),
            traced(claim_id, f"{claim_id}-{attempt}"),
            context=ClaimContext(claim_id),
        )
    # One claim's failure, whatever it is, must never stop the run.
    except Exception as failure:
        error = describe(failure)
    claim = api.get_claim(claim_id)
    if claim["status"] != "in_progress":
        line = (
            f"{claim_id}: failed ({shorten('error', error)})"
            if claim["decision"] is None
            else outcome(claim)
        )
    else:
        error = shorten("error", error or NO_DECISION)
        claim = api.release_claim(claim_id, error)
        where = (
            "back in the queue"
            if claim["status"] == "waiting"
            else "left for a handler"
        )
        line = f"{claim_id}: failed ({error}), {where}"
    log.info(line)
    return line


def missed(run: RunContext) -> list[str]:
    """Return the waiting claims the run should still work: its retries, then new
    claims while it has room."""
    waiting = [c["claim_id"] for c in api.list_claims() if c["status"] == "waiting"]
    retries = [c for c in waiting if c in run.worked]
    fresh = [c for c in waiting if c not in run.worked]
    room = run.room()
    return retries + (fresh if room is None else fresh[:room])


def queue_agent(llm: BaseChatModel) -> QueueAgent:
    """Build the queue agent, which keeps its conversation between turns of a run."""
    limit: Middleware = ModelCallLimitMiddleware(
        run_limit=QUEUE_MODEL_CALLS, exit_behavior="error"
    )
    return create_agent(
        llm,
        tools=QUEUE_TOOLS,
        system_prompt=api.get_instructions("queue"),
        middleware=[limit, *resilience()],
        context_schema=RunContext,
        checkpointer=InMemorySaver(),
    )


def work_queue(run: RunContext, agent: QueueAgent) -> str:
    """Let the queue agent work the run, sending it back for any claims it missed,
    and return its summary."""
    # One tool call at a time, so the cap holds when several claims are handed over.
    config: RunnableConfig = {
        "configurable": {"thread_id": f"run-{run.run_id}"},
        "max_concurrency": 1,
    }
    state = agent.invoke(ask("Please work the queue."), config, context=run)
    for _ in range(MAX_NUDGES):
        left = missed(run)
        if not left:
            break
        reminder = (
            "Before you finish: these waiting claims are still to be worked in this "
            f"run: {', '.join(left)}. Work them with work_claim, update the to-do "
            "list, then write the summary again."
        )
        state = agent.invoke(ask(reminder), config, context=run)
    return state["messages"][-1].text or NO_SUMMARY


def run_queue(cap: int, llm: BaseChatModel, claim_llm: BaseChatModel) -> str:
    """Work the queue, up to `cap` claims (0 for all), and return the summary."""
    run_id = api.start_run(cap)["run_id"]
    run = RunContext(run_id, cap, partial(work_claim, agent=claim_agent(claim_llm)))
    summary = NO_SUMMARY
    try:
        summary = work_queue(run, queue_agent(llm))
    finally:
        api.finish_run(run_id, summary)
    log.info(summary)
    return summary
