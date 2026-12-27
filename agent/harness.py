"""The harness: a queue agent works the run, and a claim graph works each claim.

The claim graph is LangGraph by hand, in the shape of the Week 2 Day 3 lab. Its
state is saved after every step, so a claim stopped partway carries on from where
it got to, and an approval over the limit waits for a handler's sign-off.
"""

import contextvars
import json
import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any, TypedDict

import httpx
from langchain.agents import create_agent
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
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.errors import EmptyInputError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime
from langgraph.types import Command, RetryPolicy, interrupt
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from agent import api
from agent.tools import CLAIM_TOOLS, QUEUE_TOOLS, ClaimContext, RunContext

log = logging.getLogger(__name__)

# Each middleware has its own state type, so a list of them is typed loosely.
Middleware = AgentMiddleware[Any, Any, Any]
ClaimGraph = CompiledStateGraph[Any, ClaimContext, Any, Any]
QueueAgent = CompiledStateGraph[Any, RunContext, Any, Any]
Saver = BaseCheckpointSaver[Any]

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openai/gpt-6-luna"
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
# Our tables and the checkpoints live in their own schema, through at most this
# many connections from each process.
SCHEMA = "undercover"
POOL_SIZE = 4
# Tool results are long JSON; the dashboard only needs enough to follow along.
STEP_LENGTH: dict[api.StepKind, int] = {
    "tool_call": 600,
    "tool_result": 200,
    "read": 200,
    "reply": 2000,
    "error": 600,
    "payment": 200,
}
NO_DECISION = "The agent finished without completing the claim"
NO_SUMMARY = "The run stopped before the agent wrote a summary."


class TooManyModelCalls(Exception):
    """The claim agent went past its limit on model calls."""


class NoDecision(Exception):
    """The claim agent finished without deciding the claim."""


class ClaimState(TypedDict):
    """What the graph keeps for one claim."""

    messages: Annotated[list[AnyMessage], add_messages]
    model_calls: int
    signed_off_by: str
    # The approved payout, which comes with the sign-off, so the graph doesn't read
    # the claim again on the way to the payment.
    payout: float


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or GPT-6 Luna by default."""
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
        timeout=MODEL_TIMEOUT,
        # The graph's retry policy retries, so the client doesn't retry as well.
        max_retries=0,
    )


def postgres_pool(url: str) -> ConnectionPool:
    """Build the checkpointer's pool of connections, not yet open, with the
    settings LangGraph asks for."""
    return ConnectionPool(
        url,
        min_size=1,
        max_size=POOL_SIZE,
        open=False,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
    )


def checkpointer() -> Saver:
    """Return the Postgres checkpointer when DATABASE_URL is set, ready to use, or
    one in memory that doesn't outlast the process."""
    url = os.getenv("DATABASE_URL")
    if not url:
        return InMemorySaver()
    pool = postgres_pool(url)
    pool.open()
    with pool.connection() as connection:
        connection.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    saver = PostgresSaver(pool)  # pyright: ignore[reportArgumentType]
    saver.setup()
    return saver


def shorten(kind: api.StepKind, text: str) -> str:
    limit = STEP_LENGTH[kind]
    return text if len(text) <= limit else text[:limit] + "…"


def step(kind: api.StepKind, content: str) -> api.Step:
    return {"kind": kind, "content": shorten(kind, content)}


def now() -> datetime:
    return datetime.now(UTC)


def money(amount: float) -> str:
    return f"${amount:,.2f}"


def refusal(error: api.Refused) -> str:
    """Show the model why the backend refused; any other error stops the graph."""
    return str(error)


def retry(retry_on: type[Exception] | Callable[[Exception], bool]) -> RetryPolicy:
    return RetryPolicy(
        max_attempts=RETRIES + 1, initial_interval=RETRY_DELAY, retry_on=retry_on
    )


def model_failed(error: Exception) -> bool:
    """A failed model call is retried, but not our own reasons to stop."""
    return not isinstance(error, TooManyModelCalls | NoDecision | api.Refused)


def ask(text: str) -> InputAgentState:
    """Give an agent one message from the user."""
    return {"messages": [HumanMessage(text)]}


def traced(claim_id: str, session: str) -> RunnableConfig:
    """Trace a claim's work in Langfuse, in one session, when Langfuse is set up."""
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        return {}
    return {
        "callbacks": [CallbackHandler()],
        "run_name": claim_id,
        "metadata": {"langfuse_session_id": session, "langfuse_tags": [claim_id]},
    }


def settle(claim: dict[str, Any]) -> str:
    """Choose what follows the agent's work: nothing for a decline or referral, the
    payment for an approval, unless the backend says it needs a sign-off first."""
    decision = claim["decision"]
    if decision is None:
        raise NoDecision(NO_DECISION)
    if decision["decision"] != "approve" or claim["payment"]:
        return END
    return "sign_off" if claim["needs_sign_off"] else "pay"


def model_steps(message: AIMessage) -> list[api.Step]:
    """The tool calls the model asked for, or its reply, as steps."""
    if message.tool_calls:
        return [
            step("tool_call", f"{call['name']}({json.dumps(call['args'])})")
            for call in message.tool_calls
        ]
    return [step("reply", message.text)] if message.text else []


class ClaimNodes:
    """The claim graph's nodes that call the model and the tools."""

    def __init__(self, llm: BaseChatModel) -> None:
        self.model_with_tools = llm.bind_tools(CLAIM_TOOLS)
        self.system_message = SystemMessage(api.get_instructions("claim"))
        self.tool_node = ToolNode(CLAIM_TOOLS, handle_tool_errors=refusal)

    def agent(
        self, state: ClaimState, runtime: Runtime[ClaimContext]
    ) -> dict[str, Any]:
        """Call the model with the conversation so far, and record what it does and
        costs, in one call to the backend."""
        calls = state.get("model_calls", 0)
        if calls >= CLAIM_MODEL_CALLS:
            raise TooManyModelCalls(f"The agent made {calls} model calls")
        message = self.model_with_tools.invoke(
            [self.system_message, *state["messages"]]
        )
        api.record_model_call(
            runtime.context.claim_id,
            runtime.context.run_id,
            message.response_metadata.get("token_usage", {}),
            model_steps(message),
        )
        return {"messages": [message], "model_calls": calls + 1}

    def tools(
        self, state: ClaimState, runtime: Runtime[ClaimContext]
    ) -> dict[str, Any]:
        """Run the tools the model asked for, and record each result. A tool's
        artifact, such as a section it read, is recorded as its step."""
        result = self.tool_node.invoke(state)
        steps = [
            step(*m.artifact)
            if m.artifact
            else step("tool_result", f"{m.name}: {m.text}")
            for m in result["messages"]
        ]
        api.record_steps(runtime.context.claim_id, steps)
        return result


def sign_off(state: ClaimState, runtime: Runtime[ClaimContext]) -> dict[str, Any]:
    """Wait for a handler to sign off a payout over the limit.

    On resume LangGraph runs this node again from the top, so it does nothing but
    wait. The sign-off comes with the payout, so neither this node nor `pay` reads
    the claim again: on Supabase each read is a round trip."""
    answer = interrupt({"claim_id": runtime.context.claim_id})
    return {"signed_off_by": answer["handler_id"], "payout": answer["payout"]}


def pay(state: ClaimState, runtime: Runtime[ClaimContext]) -> None:
    """Pay the approved payout. The backend treats a second payment as done."""
    claim_id = runtime.context.claim_id
    # Without a sign-off, as for a payout under the limit, the payout is read.
    payout = state.get("payout") or api.get_claim(claim_id)["decision"]["payout"]
    payment = api.pay_claim(claim_id, payout)["payment"]
    paid = f"Paid {money(payment['amount'])}"
    if payment["signed_off_by"]:
        paid += (
            f", signed off by {payment['signed_off_by']} at {payment['signed_off_at']}"
        )
    api.record_steps(claim_id, [step("payment", paid)])


def begin(state: ClaimState, runtime: Runtime[ClaimContext]) -> str:
    """Start with the agent, unless an earlier attempt approved the claim."""
    claim = api.get_claim(runtime.context.claim_id)
    decision = claim["decision"]
    if decision and decision["decision"] == "approve":
        return settle(claim)
    return "agent"


def after_agent(state: ClaimState, runtime: Runtime[ClaimContext]) -> str:
    """Run the tools the model asked for, or settle the claim."""
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    return settle(api.get_claim(runtime.context.claim_id))


def claim_graph(llm: BaseChatModel, saver: Saver) -> ClaimGraph:
    """Build the claim graph, which works one claim on its own thread."""
    nodes = ClaimNodes(llm)
    builder = StateGraph(ClaimState, context_schema=ClaimContext)
    builder.add_node("agent", nodes.agent, retry_policy=retry(model_failed))
    builder.add_node("tools", nodes.tools, retry_policy=retry(httpx.TransportError))
    builder.add_node("sign_off", sign_off)
    builder.add_node("pay", pay, retry_policy=retry(httpx.TransportError))

    builder.add_conditional_edges(START, begin, ["agent", "sign_off", "pay", END])
    builder.add_conditional_edges(
        "agent", after_agent, ["tools", "sign_off", "pay", END]
    )
    builder.add_edge("tools", "agent")
    builder.add_edge("sign_off", "pay")
    builder.add_edge("pay", END)
    return builder.compile(checkpointer=saver)


def describe(error: Exception) -> str:
    if isinstance(error, NoDecision):
        return str(error)
    return f"{type(error).__name__}: {error}"


def outcome(claim: dict[str, Any]) -> str:
    """Describe a decided claim and where it stands in one line."""
    claim_id, status, decision = claim["claim_id"], claim["status"], claim["decision"]
    return f"{claim_id}: {decision['decision']} ${decision['payout']:,.2f} ({status})"


def thread(claim_id: str, thread_id: str) -> RunnableConfig:
    """The config for a claim's thread, traced in a session named after it."""
    return {**traced(claim_id, thread_id), "configurable": {"thread_id": thread_id}}


def run_thread(
    claim: dict[str, Any],
    graph: ClaimGraph,
    run_id: int | None,
    start: Command[Any] | InputAgentState | None,
) -> None:
    """Run a claim's graph on its thread, once. A claim with no thread, such as one
    left for a handler and then signed off, runs on a thread of its own."""
    claim_id = claim["claim_id"]
    thread_id = claim["thread_id"] or f"{claim_id}-{claim['attempts']}-sign-off"
    # In a fresh context the graph starts its own run even when the queue agent's
    # tool calls it, as Langfuse gives a trace its session only at the root.
    contextvars.Context().run(
        graph.invoke,
        start,
        thread(claim_id, thread_id),
        context=ClaimContext(claim_id, run_id),
        durability="sync",
    )


def carry_on(claim: dict[str, Any], graph: ClaimGraph, run_id: int | None) -> None:
    """Carry on with a claim in progress: past the sign-off if a handler has signed
    off, otherwise from its last saved step.

    The start is chosen from the claim, so the thread's state is loaded once, by
    the run itself: on Supabase a load is about three round trips. A resume with
    the sign-off also carries on a thread stopped after the pause, and runs nothing
    on one that has finished."""
    start = None
    # A claim with no thread of its own, one left for a handler and then signed
    # off, never paused, so it carries on, or starts below.
    if claim["sign_off"] and claim["thread_id"]:
        payout = claim["decision"]["payout"]
        start = Command(resume={**claim["sign_off"], "payout": payout})
    try:
        run_thread(claim, graph, run_id, start)
    except EmptyInputError:
        # Nothing saved: the claim was stopped between `start_claim` and the
        # graph's first checkpoint, or has no thread yet. LangGraph refuses before
        # it runs or saves anything, so the thread starts afresh.
        first = ask(f"Please work claim {claim['claim_id']}.")
        run_thread(claim, graph, run_id, first)


def work_claim(claim_id: str, graph: ClaimGraph, run_id: int | None) -> str:
    """Work one claim and return its outcome in one line: a waiting claim on a new
    thread, a claim already in progress from where it got to."""

    def work() -> None:
        claim = api.get_claim(claim_id)
        if claim["status"] == "in_progress":
            carry_on(claim, graph, run_id)
        else:
            started = api.start_claim(claim_id)
            first = ask(f"Please work claim {claim_id}.")
            run_thread(started, graph, run_id, first)

    return attempt(claim_id, work, run_id)


def continue_claim(claim: dict[str, Any], graph: ClaimGraph) -> str:
    """Carry on with a claim in progress that has just been read, such as one a
    handler signed off, and return its outcome in one line."""
    work = partial(carry_on, claim, graph, None)
    return attempt(claim["claim_id"], work, None)


def attempt(claim_id: str, work: Callable[[], None], run_id: int | None) -> str:
    """Work an attempt at a claim, record the time it took, and return its outcome
    in one line.

    Any failure is a failed attempt: the claim goes back in the queue, or is left
    for a handler after its second failure, and the failure is the outcome.
    """
    error = ""
    started = now()
    try:
        work()
    # One claim's failure, whatever it is, must never stop the run.
    except Exception as failure:
        error = describe(failure)
    finally:
        seconds = (now() - started).total_seconds()
        api.record_work(claim_id, run_id, started.isoformat(), seconds)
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


def carry_on_all(graph: ClaimGraph) -> list[str]:
    """Carry on with every claim left in progress, such as by a run that was
    stopped, and return their outcomes."""
    claims = [c["claim_id"] for c in api.list_claims() if c["status"] == "in_progress"]
    return [work_claim(claim_id, graph, None) for claim_id in claims]


def tool_refusal(error: Exception, request: ToolCallRequest) -> str | None:
    """Show the model why the backend refused; let any other error stop the agent."""
    return str(error) if isinstance(error, api.Refused) else None


def resilience() -> list[Middleware]:
    """Retry failed model calls, and tool calls that fail to reach the backend, and
    give the model the backend's refusals to read."""
    return [
        ModelRetryMiddleware(
            max_retries=RETRIES, initial_delay=RETRY_DELAY, on_failure="error"
        ),
        ToolErrorMiddleware(tool_refusal),
        ToolRetryMiddleware(
            max_retries=RETRIES,
            retry_on=(httpx.TransportError,),
            initial_delay=RETRY_DELAY,
        ),
    ]


def missed(run: RunContext) -> list[str]:
    """Return the waiting claims the run should still work: its retries, then new
    claims while it has room."""
    waiting = [c["claim_id"] for c in api.list_claims() if c["status"] == "waiting"]
    retries = [c for c in waiting if c in run.worked]
    fresh = [c for c in waiting if c not in run.worked]
    room = run.room()
    return retries + (fresh if room is None else fresh[:room])


def queue_agent(llm: BaseChatModel, saver: Saver) -> QueueAgent:
    """Build the queue agent, which keeps its conversation, saved, through a run."""
    limit: Middleware = ModelCallLimitMiddleware(
        run_limit=QUEUE_MODEL_CALLS, exit_behavior="error"
    )
    return create_agent(
        llm,
        tools=QUEUE_TOOLS,
        system_prompt=api.get_instructions("queue"),
        middleware=[limit, *resilience()],
        context_schema=RunContext,
        checkpointer=saver,
    )


def queue_config(run_id: int) -> RunnableConfig:
    # One tool call at a time, so the cap holds when several claims are handed over.
    return {"configurable": {"thread_id": f"run-{run_id}"}, "max_concurrency": 1}


def worked_in(agent: QueueAgent, run_id: int) -> set[str]:
    """Return the claims a run has handed to work_claim, from its saved messages."""
    messages = agent.get_state(queue_config(run_id)).values.get("messages", [])
    return {
        call["args"]["claim_id"]
        for message in messages
        if isinstance(message, AIMessage)
        for call in message.tool_calls
        if call["name"] == "work_claim"
    }


def work_queue(run: RunContext, agent: QueueAgent) -> str:
    """Let the queue agent work the run, from where it got to if it was stopped,
    sending it back for any claims it missed, and return its summary."""
    config = queue_config(run.run_id)
    saved = agent.get_state(config).values
    start = None if saved else ask("Please work the queue.")
    state = agent.invoke(start, config, context=run, durability="sync")
    for _ in range(MAX_NUDGES):
        left = missed(run)
        if not left:
            break
        reminder = (
            "Before you finish: these waiting claims are still to be worked in this "
            f"run: {', '.join(left)}. Work them with work_claim, update the to-do "
            "list, then write the summary again."
        )
        state = agent.invoke(ask(reminder), config, context=run, durability="sync")
    return state["messages"][-1].text or NO_SUMMARY


def run_queue(
    cap: int, llm: BaseChatModel, claim_llm: BaseChatModel, saver: Saver
) -> str:
    """Carry on with any claims left in progress, then finish the latest run if it
    was stopped, or else work the queue up to `cap` claims (0 for all). Return the
    run's summary."""
    graph = claim_graph(claim_llm, saver)
    carry_on_all(graph)
    agent = queue_agent(llm, saver)
    latest = api.get_latest_run()
    if latest is not None and latest["finished_at"] is None:
        run_id, cap = latest["run_id"], latest["cap"]
        log.info(f"Finishing run {run_id}, which was stopped")
    else:
        run_id = api.start_run(cap)["run_id"]
    run = RunContext(run_id, cap, partial(work_claim, graph=graph, run_id=run_id))
    run.worked |= worked_in(agent, run_id)
    # A run that fails is finished; one that is stopped, by Ctrl-C or a killed
    # process, is left for the next run to finish.
    try:
        summary = work_queue(run, agent)
    except Exception:
        api.finish_run(run_id, NO_SUMMARY)
        raise
    api.finish_run(run_id, summary)
    log.info(summary)
    return summary
