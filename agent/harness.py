"""The harness: a claim graph works each claim, on a thread of its own.

The claim graph is LangGraph by hand, in the shape of the Week 2 Day 3 lab. Its
state is saved after every step, so a claim stopped partway carries on from where
it got to, and an approval over the limit waits for a handler's sign-off. A security
check reads each claim first, and one it flags is referred without the claim agent.
"""

import contextvars
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any, TypedDict

import httpx
from langchain.agents.middleware import InputAgentState
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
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

from agent import api, check
from agent.tools import CLAIM_TOOLS, ClaimContext, claim_text

log = logging.getLogger(__name__)

ClaimGraph = CompiledStateGraph[Any, ClaimContext, Any, Any]
Saver = BaseCheckpointSaver[Any]

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
MODEL_TIMEOUT = 120
# Retries for a failed model call, or a backend call that fails on the network,
# with backoff from this many seconds.
RETRIES = 2
RETRY_DELAY = 2.0
# A claim takes about ten model calls; past this the agent is going round in circles.
CLAIM_MODEL_CALLS = 30
# Our tables and the checkpoints live in their own schema, through at most this
# many connections from each process.
SCHEMA = "undercover"
POOL_SIZE = 4
# How long a claim waits for a connection, with 25 claims sharing them.
POOL_TIMEOUT = 120
# Tool results are long JSON; the dashboard only needs enough to follow along.
STEP_LENGTH: dict[api.StepKind, int] = {
    "check": 600,
    "tool_call": 600,
    "tool_result": 200,
    "read": 200,
    "reply": 2000,
    "error": 600,
    "payment": 200,
}
# What a claim the check flags is referred under, in place of a section.
CHECK_SECTION = "Security check"
NO_DECISION = "The agent finished without completing the claim"
# The provider is busy or slow: the claim isn't at fault, so it is left in progress
# for the dispatcher to carry on with after a wait.
BUSY = (ModelRateLimitError, ModelTimeoutError)


class TooManyModelCalls(Exception):
    """The claim agent went past its limit on model calls."""


class NoDecision(Exception):
    """The claim agent finished without deciding the claim."""


class ClaimState(TypedDict):
    """What the graph keeps for one claim."""

    messages: Annotated[list[AnyMessage], add_messages]
    # Why the security check flagged the claim, or None if it didn't.
    flagged: str | None
    model_calls: int
    signed_off_by: str
    # The approved payout, which comes with the sign-off, so the graph doesn't read
    # the claim again on the way to the payment.
    payout: float


@dataclass(frozen=True)
class Outcome:
    """How an attempt at a claim ended, and where the claim now stands."""

    line: str
    status: str


class ClaimsInHand:
    """The claims this process is working, so that a dispatch and a resume after a
    sign-off never work the same claim at once."""

    def __init__(self) -> None:
        self.claims: set[str] = set()
        self.changed = threading.Condition()

    @contextmanager
    def hold(self, claim_id: str, *, wait: bool) -> Iterator[bool]:
        """Hold a claim, waiting for it if asked to, and say whether we have it."""
        with self.changed:
            if wait:
                self.changed.wait_for(lambda: claim_id not in self.claims)
            held = claim_id not in self.claims
            self.claims.add(claim_id)
        try:
            yield held
        finally:
            if held:
                with self.changed:
                    self.claims.remove(claim_id)
                    self.changed.notify_all()


in_hand = ClaimsInHand()


def model(configuration: dict[str, Any], **options: Any) -> ChatOpenAI:
    """Return a configuration's model, on OpenRouter. The effort `default` is a
    model's own, for a free model that may have no levels."""
    effort = configuration["reasoning_effort"]
    return ChatOpenAI(
        model=configuration["model"],
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if effort == "default" else effort,
        # The graph and the dispatcher retry, so the client doesn't retry as well.
        **{"timeout": MODEL_TIMEOUT, "max_retries": 0, **options},
    )


def postgres_pool(url: str) -> ConnectionPool:
    """Build the checkpointer's pool of connections, not yet open, with the
    settings LangGraph asks for."""
    return ConnectionPool(
        url,
        min_size=1,
        max_size=POOL_SIZE,
        timeout=POOL_TIMEOUT,
        open=False,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
    )


def savers() -> Callable[[], Saver]:
    """Return a function that gives each claim run its checkpointer: on Postgres
    when DATABASE_URL is set, otherwise one in memory that doesn't outlast the
    process. A PostgresSaver holds a lock around every read and write, so each run
    has a saver of its own, on one small pool, and they don't take turns."""
    url = os.getenv("DATABASE_URL")
    if not url:
        memory = InMemorySaver()
        return lambda: memory
    pool = postgres_pool(url)
    pool.open()
    with pool.connection() as connection:
        connection.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    PostgresSaver(pool).setup()  # pyright: ignore[reportArgumentType]
    return lambda: PostgresSaver(pool)  # pyright: ignore[reportArgumentType]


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
    """A failed model call is retried, but not our own reasons to stop, nor a busy
    provider, which the dispatcher waits for."""
    ours = (TooManyModelCalls, NoDecision, api.Refused, api.Stopped)
    return not isinstance(error, ours + BUSY)


def ask(text: str) -> InputAgentState:
    """Give an agent one message from the user."""
    return {"messages": [HumanMessage(text)]}


def traced(claim_id: str, session: str, run_id: int | None) -> RunnableConfig:
    """Trace a claim's work, tagged with the claim and its run."""
    tags = [claim_id] if run_id is None else [claim_id, f"run-{run_id}"]
    return trace(claim_id, session, tags)


def trace(name: str, session: str, tags: list[str]) -> RunnableConfig:
    """Trace some work in Langfuse, in one session, when Langfuse is set up."""
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        return {}
    return {
        "callbacks": [CallbackHandler()],
        "run_name": name,
        "metadata": {"langfuse_session_id": session, "langfuse_tags": tags},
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


def check_result(found: check.Screening) -> str:
    """What the check found, as the claim's page and a referral say it."""
    if found.instructions_found:
        return f"The security check found an instruction. {found.reason}"
    return f"The security check found no instruction. {found.reason}"


def model_steps(message: AIMessage) -> list[api.Step]:
    """The tool calls the model asked for, or its reply, as steps."""
    if message.tool_calls:
        return [
            step("tool_call", f"{call['name']}({json.dumps(call['args'])})")
            for call in message.tool_calls
        ]
    return [step("reply", message.text)] if message.text else []


class ClaimNodes:
    """The claim graph's nodes that call a model or the tools."""

    def __init__(
        self, llm: BaseChatModel, checker: BaseChatModel, instructions: str
    ) -> None:
        self.screen = check.screen(checker)
        self.model_with_tools = llm.bind_tools(CLAIM_TOOLS)
        self.system_message = SystemMessage(instructions)
        self.tool_node = ToolNode(CLAIM_TOOLS, handle_tool_errors=refusal)

    def check(
        self, state: ClaimState, runtime: Runtime[ClaimContext]
    ) -> dict[str, str | None]:
        """Have the check read the claim, and record what it found and what it cost.
        An answer that can't be read still cost something."""
        claim_id = runtime.context.claim_id
        question = check.ask_about(claim_text(claim_id))
        started = time.monotonic()
        answer = self.screen.invoke(question)["raw"]
        seconds = time.monotonic() - started
        found = check.read(answer)
        api.record_model_call(
            claim_id,
            runtime.context.run_id,
            answer.response_metadata.get("token_usage", {}),
            seconds,
            [step("check", check_result(found))] if found else [],
        )
        if found is None:
            raise check.UnreadableCheck("The security check's answer couldn't be read")
        return {"flagged": check_result(found) if found.instructions_found else None}

    def agent(
        self, state: ClaimState, runtime: Runtime[ClaimContext]
    ) -> dict[str, Any]:
        """Call the model with the conversation so far, and record what it does and
        costs, in one call to the backend."""
        calls = state.get("model_calls", 0)
        if calls >= CLAIM_MODEL_CALLS:
            raise TooManyModelCalls(f"The agent made {calls} model calls")
        started = time.monotonic()
        message = self.model_with_tools.invoke(
            [self.system_message, *state["messages"]]
        )
        seconds = time.monotonic() - started
        api.record_model_call(
            runtime.context.claim_id,
            runtime.context.run_id,
            message.response_metadata.get("token_usage", {}),
            seconds,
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


def refer(state: ClaimState, runtime: Runtime[ClaimContext]) -> None:
    """Refer a claim the check flagged. The claim agent's model never sees it."""
    reason = state["flagged"] or ""
    api.record_decision(runtime.context.claim_id, "refer", 0, reason, CHECK_SECTION)


def begin(state: ClaimState, runtime: Runtime[ClaimContext]) -> str:
    """Start with the security check, unless an earlier attempt approved the claim."""
    claim = api.get_claim(runtime.context.claim_id)
    decision = claim["decision"]
    if decision and decision["decision"] == "approve":
        return settle(claim)
    return "check"


def after_check(state: ClaimState) -> str:
    return "refer" if state["flagged"] else "agent"


def after_agent(state: ClaimState, runtime: Runtime[ClaimContext]) -> str:
    """Run the tools the model asked for, or settle the claim."""
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    return settle(api.get_claim(runtime.context.claim_id))


def claim_graphs(
    llm: BaseChatModel,
    checker: BaseChatModel,
    instructions: str,
    new_saver: Callable[[], Saver],
) -> Callable[[], ClaimGraph]:
    """Build the claim graph once, and return a function that compiles it for one
    claim run, with a checkpointer of its own."""
    nodes = ClaimNodes(llm, checker, instructions)
    builder = StateGraph(ClaimState, context_schema=ClaimContext)
    builder.add_node("check", nodes.check, retry_policy=retry(model_failed))
    builder.add_node("refer", refer, retry_policy=retry(httpx.TransportError))
    builder.add_node("agent", nodes.agent, retry_policy=retry(model_failed))
    builder.add_node("tools", nodes.tools, retry_policy=retry(httpx.TransportError))
    builder.add_node("sign_off", sign_off)
    builder.add_node("pay", pay, retry_policy=retry(httpx.TransportError))

    builder.add_conditional_edges(START, begin, ["check", "sign_off", "pay", END])
    builder.add_conditional_edges("check", after_check, ["refer", "agent"])
    builder.add_edge("refer", END)
    builder.add_conditional_edges(
        "agent", after_agent, ["tools", "sign_off", "pay", END]
    )
    builder.add_edge("tools", "agent")
    builder.add_edge("sign_off", "pay")
    builder.add_edge("pay", END)
    return lambda: builder.compile(checkpointer=new_saver())


def describe(error: Exception) -> str:
    if isinstance(error, NoDecision):
        return str(error)
    return f"{type(error).__name__}: {error}"


def outcome(claim: dict[str, Any]) -> str:
    """Describe a decided claim and where it stands in one line."""
    claim_id, status, decision = claim["claim_id"], claim["status"], claim["decision"]
    return f"{claim_id}: {decision['decision']} ${decision['payout']:,.2f} ({status})"


def thread(claim_id: str, thread_id: str, run_id: int | None) -> RunnableConfig:
    """The config for a claim's thread, traced in a session named after it."""
    return {
        **traced(claim_id, thread_id, run_id),
        "configurable": {"thread_id": thread_id},
    }


def clear_copy(claim: dict[str, Any], graph: ClaimGraph, thread_id: str) -> None:
    """Clear a finished copy's saved progress. Nobody signs off an evaluation's copy,
    so even one held for a sign-off is finished."""
    saver = graph.checkpointer
    if claim["evaluation_id"] is not None and isinstance(saver, BaseCheckpointSaver):
        saver.delete_thread(thread_id)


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
    try:
        # In a fresh context the graph starts its own run even inside the
        # dispatcher's, as Langfuse gives a trace its session only at the root.
        contextvars.Context().run(
            graph.invoke,
            start,
            thread(claim_id, thread_id, run_id),
            context=ClaimContext(claim_id, run_id),
            durability="sync",
        )
    # Both carry on on the same thread.
    except (*BUSY, EmptyInputError):
        raise
    except Exception:
        clear_copy(claim, graph, thread_id)
        raise
    clear_copy(claim, graph, thread_id)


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


def work_claim(claim_id: str, graph: ClaimGraph, run_id: int | None) -> Outcome:
    """Work one claim: a waiting claim on a new thread, a claim in progress from
    where it got to. This is all the dispatcher asks of the claim agent."""

    def work() -> None:
        claim = api.get_claim(claim_id)
        if claim["status"] == "in_progress":
            carry_on(claim, graph, run_id)
        else:
            started = api.start_claim(claim_id)
            first = ask(f"Please work claim {claim_id}.")
            run_thread(started, graph, run_id, first)

    with in_hand.hold(claim_id, wait=False) as held:
        if not held:
            log.info(f"{claim_id}: skipped, as it is already being worked")
            return Outcome(f"{claim_id}: skipped", "in_progress")
        return attempt(claim_id, work, run_id)


def continue_claim(claim_id: str, graph: ClaimGraph) -> None:
    """Carry on with a claim a handler has signed off, once nothing else in this
    process is working it."""
    with in_hand.hold(claim_id, wait=True):
        claim = api.get_claim(claim_id)
        if claim["status"] != "in_progress":
            status = claim["status"]
            log.info(f"{claim_id} is {status}, so there is nothing to carry on with")
            return
        attempt(claim_id, partial(carry_on, claim, graph, None), None)


def attempt(claim_id: str, work: Callable[[], None], run_id: int | None) -> Outcome:
    """Work an attempt at a claim, and record the time it took.

    A busy provider, or a round that has ended, is raised, with the claim still in
    progress. Any other failure
    is a failed attempt: the claim goes back in the queue, or is left for a handler
    after its second failure, and the failure is the outcome.
    """
    error = ""
    started = now()
    try:
        work()
    except (*BUSY, api.Stopped):
        raise
    # One claim's failure, whatever it is, must never stop the run.
    except Exception as failure:
        error = describe(failure)
    finally:
        seconds = (now() - started).total_seconds()
        api.record_work(claim_id, run_id, started.isoformat(), seconds)
    claim = api.get_claim(claim_id)
    # Signed off while the graph was pausing: the resume is waiting to pay it.
    signed_off = not error and claim["sign_off"]
    if claim["status"] != "in_progress" or signed_off:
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
    return Outcome(line, claim["status"])
