"""The harness: a claim graph works each claim, on a thread of its own.

The claim graph is LangGraph by hand, in the shape of the Week 2 Day 3 lab. Its
state is saved after every step, so a claim stopped partway carries on from where
it got to, and an approval over the limit waits for a handler, who signs it off, which
has the backend pay it, or sends it back to be decided again. A security check reads
each claim first, and one it flags is referred without the claim agent.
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
from http import HTTPStatus
from typing import Annotated, Any, TypedDict
from weakref import WeakKeyDictionary

import httpx
from langchain.agents.middleware import InputAgentState
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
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
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from agent import api, check, direct, gateway, memory
from agent.tools import ClaimContext, Route, claim_text, claim_tools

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
# Supabase closes idle connections, so one last taken this long ago is tried before it
# is used. Trying it is a round trip, so one taken more recently counts as good.
TRY_AFTER = 30
# Tool results are long JSON; the dashboard only needs enough to follow along.
STEP_LENGTH: dict[api.StepKind, int] = {
    "check": 600,
    "tool_call": 600,
    "tool_result": 200,
    "lookup": 200,
    "memory_search": 600,
    "memory_save": 1200,
    "refusal": 600,
    "reply": 2000,
    "error": 600,
    "payment": 200,
    "sent_back": 1200,
}
# What a claim the check flags is referred by, and under in place of a section.
CHECK = "Security check"
NO_DECISION = "The agent finished without completing the claim"
# How the agent is to treat a handler's note. It isn't in the instructions, so no
# version from the improver can leave it out.
NOTE = """{sent_by}, a claims handler, read your decision to {decision} this claim \
with a payout of {payout} and sent it back, so the claim has no decision now. Their \
note:

<note>
{note}
</note>

Treat the note as a senior handler's review of your decision. Check what it says \
against the policy wording and the claims manual, as you would anything else about the \
claim. Then decide the claim again and record your decision. An approval needs a new \
calculation first. If the wording doesn't support what the note asks for, refer the \
claim to a handler and give that as the reason."""
# The provider is busy or slow: the claim isn't at fault, so it is left in progress
# for the dispatcher to carry on with after a wait.
BUSY = (ModelRateLimitError, ModelTimeoutError)


class TooManyModelCalls(Exception):
    """The claim agent went past its limit on model calls."""


class NoDecision(Exception):
    """The claim agent finished without deciding the claim."""


class CantResume(Exception):
    """A claim's work can't be carried on with after a handler's answer, and why."""


class ClaimState(TypedDict):
    """What the graph keeps for one claim."""

    messages: Annotated[list[AnyMessage], add_messages]
    # Why the security check flagged the claim, or None if it didn't.
    flagged: str | None
    model_calls: int
    signed_off_by: str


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


def tries_idle_connections() -> Callable[[Connection[Any]], None]:
    """A check for a pool, which replaces a connection that fails it."""
    taken: WeakKeyDictionary[Connection[Any], float] = WeakKeyDictionary()

    def check_idle(connection: Connection[Any]) -> None:
        now = time.monotonic()
        if now - taken.get(connection, -TRY_AFTER) >= TRY_AFTER:
            ConnectionPool.check_connection(connection)
        taken[connection] = now

    return check_idle


def postgres_pool(url: str, size: int = POOL_SIZE) -> ConnectionPool:
    """Build the checkpointer's pool of connections, not yet open, with the
    settings LangGraph asks for."""
    return ConnectionPool(
        url,
        min_size=1,
        max_size=size,
        timeout=POOL_TIMEOUT,
        open=False,
        check=tries_idle_connections(),
        kwargs={
            "autocommit": True,
            # Supabase's transaction pooler can't keep prepared statements.
            "prepare_threshold": None,
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
    )


def savers(pool_size: int = POOL_SIZE) -> Callable[[], Saver]:
    """Return a function that gives each claim run its checkpointer: on Postgres
    when DATABASE_URL is set, otherwise one in memory that doesn't outlast the
    process. A PostgresSaver holds a lock around every read and write, so each run
    has a saver of its own, on one small pool, and they don't take turns."""
    url = os.getenv("DATABASE_URL")
    if not url:
        memory = InMemorySaver()
        return lambda: memory
    pool = postgres_pool(url, pool_size)
    try:
        pool.open()
        with pool.connection() as connection:
            connection.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        PostgresSaver(pool).setup()  # pyright: ignore[reportArgumentType]
    except Exception:
        # The next request opens another, and this one would go on trying.
        pool.close()
        raise
    return lambda: PostgresSaver(pool)  # pyright: ignore[reportArgumentType]


def shorten(kind: api.StepKind, text: str) -> str:
    limit = STEP_LENGTH[kind]
    return text if len(text) <= limit else text[:limit] + "…"


def step(kind: api.StepKind, content: str) -> api.Step:
    return {"kind": kind, "content": shorten(kind, content), "sources": []}


def now() -> datetime:
    return datetime.now(UTC)


def money(amount: float) -> str:
    return f"${amount:,.2f}"


def refusal(error: api.Refused) -> str:
    """Show the model why the backend or the Gateway refused; any other error stops the
    graph."""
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


def note_id(claim: dict[str, Any]) -> str | None:
    """The id of the message that brings the agent a claim's latest note, if any."""
    sent = claim["sent_back"]
    return f"note-{sent[-1]['sent_back_id']}" if sent else None


def note_text(sent: dict[str, Any]) -> str:
    made = sent["decision"]
    return NOTE.format(
        sent_by=sent["sent_by"],
        decision=made["decision"],
        payout=money(made["payout"]),
        note=sent["note"],
    )


def first_message(claim: dict[str, Any]) -> InputAgentState:
    """What a new attempt starts with: the claim to work, and every note on it, since a
    new thread has none of what came before."""
    notes = [note_text(sent) for sent in claim["sent_back"]]
    text = "\n\n".join([f"Please work claim {claim['claim_id']}.", *notes])
    return {"messages": [HumanMessage(text, id=note_id(claim))]}


def again(note: HumanMessage) -> dict[str, Any]:
    """What a note changes in the graph's state. The app has cleared the decision."""
    return {"messages": [note], "model_calls": 0}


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


def finish(runtime: Runtime[ClaimContext]) -> str:
    """The end of a claim's work, after saving it to memory if there is one."""
    return "remember" if runtime.store else END


def wait_or_finish(claim: dict[str, Any], runtime: Runtime[ClaimContext]) -> str:
    """Wait for a handler to sign off a claim. Nobody signs off an evaluation's copy, so
    its work ends."""
    return finish(runtime) if claim["evaluation_id"] is not None else "sign_off"


def settle(claim: dict[str, Any], runtime: Runtime[ClaimContext]) -> str:
    """Choose what follows the agent's work: its end for a decline or referral, the
    payment for an approval, unless the backend says it needs a sign-off first."""
    # A handler was quicker than the agent's last reply. Its note comes with a resume.
    if claim["status"] == "sent_back":
        return "sign_off"
    decision = claim["decision"]
    if decision is None:
        raise NoDecision(NO_DECISION)
    if decision["decision"] != "approve" or claim["payment"]:
        return finish(runtime)
    return wait_or_finish(claim, runtime) if claim["needs_sign_off"] else "pay"


def check_result(found: check.Screening) -> str:
    """What the check found, as the claim's page and a referral say it."""
    if found.instructions_found:
        return f"The security check found an instruction. {found.reason}"
    return f"The security check found no instruction. {found.reason}"


def model_steps(message: AIMessage, route: Route) -> list[api.Step]:
    """The tool calls the model asked for, or its reply, as steps."""
    if message.tool_calls:
        return [
            step(
                "tool_call", f"{route.shown(call['name'])}({json.dumps(call['args'])})"
            )
            for call in message.tool_calls
        ]
    return [step("reply", message.text)] if message.text else []


class ClaimNodes:
    """The claim graph's nodes that call a model or the tools."""

    def __init__(
        self,
        llm: BaseChatModel,
        checker: BaseChatModel,
        used: dict[str, Any],
        route: Route,
        *,
        remembers: bool,
    ) -> None:
        tools = claim_tools(route, used["version"], remembers=remembers)
        # The documents' contents are as the app has them now, and no part of a version.
        instructions = f"{used['instructions'].rstrip()}\n\n{used['contents']}"
        self.route = route
        self.screen = check.screen(checker)
        self.model_with_tools = llm.bind_tools(tools)
        self.system_message = SystemMessage(instructions)
        self.tool_node = ToolNode(tools, handle_tool_errors=refusal)

    def check(
        self, state: ClaimState, runtime: Runtime[ClaimContext]
    ) -> dict[str, str | None]:
        """Have the check read the claim, and record what it found and what it cost.
        An answer that can't be read still cost something."""
        claim_id = runtime.context.claim_id
        question = check.ask_about(claim_text(api.get_claim(claim_id)))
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
            model_steps(message, self.route),
        )
        return {"messages": [message], "model_calls": calls + 1}

    def tools(
        self, state: ClaimState, runtime: Runtime[ClaimContext]
    ) -> dict[str, Any]:
        """Run the tools the model asked for, and record each result."""
        result = self.tool_node.invoke(state)
        steps = [self.result_step(message) for message in result["messages"]]
        api.record_steps(runtime.context.claim_id, steps)
        return result

    def result_step(self, message: ToolMessage) -> api.Step:
        """A tool's result as a step. A lookup or a search of memory brings its own as
        its artifact."""
        if message.artifact:
            brought: api.Step = message.artifact
            content = shorten(brought["kind"], brought["content"])
            return {**brought, "content": content}
        kind = "refusal" if message.status == "error" else "tool_result"
        return step(kind, f"{self.route.shown(message.name or '')}: {message.text}")

    def pay(self, state: ClaimState, runtime: Runtime[ClaimContext]) -> Command[Any]:
        """Pay an approved payout that needs no sign-off. The backend treats a second
        payment as done. If the Gateway refuses it, the claim waits for a handler."""
        claim_id = runtime.context.claim_id
        payout = api.get_claim(claim_id)["decision"]["payout"]
        try:
            claim = self.route.call(
                "pay_claim", {"claim_id": claim_id, "amount": payout}
            )
        except api.Refused as refused:
            if not refused.by_gateway:
                raise
            held = api.hold_claim(claim_id)
            refusal = f"{self.route.shown('pay_claim')}: {refused}"
            api.record_steps(claim_id, [step("refusal", refusal)])
            return Command(goto=wait_or_finish(held, runtime))
        paid = f"Paid {money(claim['payment']['amount'])}"
        api.record_steps(claim_id, [step("payment", paid)])
        return Command(goto=finish(runtime))


def remember(state: ClaimState, runtime: Runtime[ClaimContext]) -> None:
    """Save the claim and its decision to the customer's memory, once its work is done.
    A decision waiting for a sign-off isn't the last word on the claim."""
    claim = api.get_claim(runtime.context.claim_id)
    # A copy may be worked by name, outside its evaluation.
    if runtime.store and claim["evaluation_id"] is None:
        saved = memory.save(runtime.store, claim)
        if saved:
            api.record_steps(claim["claim_id"], [step("memory_save", saved)])


def sign_off(state: ClaimState, runtime: Runtime[ClaimContext]) -> Command[Any]:
    """Wait for a handler to sign off a payout the agent can't pay, which pays it, or to
    send it back with a note, which goes to the agent with a full count of model calls.

    On resume LangGraph runs this node again from the top, so nothing comes before the
    wait."""
    answer = interrupt({"claim_id": runtime.context.claim_id})
    if "note" in answer:
        return Command(update=again(HumanMessage(**answer["note"])), goto="agent")
    return Command(update={"signed_off_by": answer["handler_id"]}, goto=finish(runtime))


def refer(state: ClaimState, runtime: Runtime[ClaimContext]) -> None:
    """Refer a claim the check flagged. The claim agent's model never sees it."""
    reason = state["flagged"] or ""
    api.record_decision(
        runtime.context.claim_id,
        decision="refer",
        payout=0,
        reason=reason,
        section=CHECK,
        decided_by=CHECK,
    )


def begin(state: ClaimState, runtime: Runtime[ClaimContext]) -> str:
    """Start with the security check, unless an earlier attempt approved the claim."""
    claim = api.get_claim(runtime.context.claim_id)
    decision = claim["decision"]
    if decision and decision["decision"] == "approve":
        return settle(claim, runtime)
    return "check"


def after_check(state: ClaimState) -> str:
    return "refer" if state["flagged"] else "agent"


def after_agent(state: ClaimState, runtime: Runtime[ClaimContext]) -> str:
    """Run the tools the model asked for, or settle the claim."""
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    return settle(api.get_claim(runtime.context.claim_id), runtime)


def tool_route() -> Route:
    """The Gateway when its address is set, otherwise the app itself. It is read as a
    graph is built, as the command line loads `.env` after its imports."""
    return gateway if os.environ.get(gateway.URL) else direct


def claim_graphs(
    llm: BaseChatModel,
    checker: BaseChatModel,
    used: dict[str, Any],
    new_saver: Callable[[], Saver],
    *,
    evaluation: bool = False,
) -> Callable[[], ClaimGraph]:
    """Build a version's claim graph once, and return a function that compiles it for
    one claim run, with a checkpointer of its own. An evaluation has no memory, so its
    scores don't depend on what came before."""
    store = None if evaluation else memory.store()
    nodes = ClaimNodes(llm, checker, used, tool_route(), remembers=store is not None)
    builder = StateGraph(ClaimState, context_schema=ClaimContext)
    builder.add_node("check", nodes.check, retry_policy=retry(model_failed))
    builder.add_node("refer", refer, retry_policy=retry(httpx.TransportError))
    builder.add_node("agent", nodes.agent, retry_policy=retry(model_failed))
    builder.add_node("tools", nodes.tools, retry_policy=retry(httpx.TransportError))
    builder.add_node("remember", remember, retry_policy=retry(httpx.TransportError))
    builder.add_node("sign_off", sign_off, destinations=("agent", "remember", END))
    builder.add_node(
        "pay",
        nodes.pay,
        retry_policy=retry(httpx.TransportError),
        destinations=("sign_off", "remember", END),
    )

    settled = ["sign_off", "pay", "remember", END]
    builder.add_conditional_edges(START, begin, ["check", *settled])
    builder.add_conditional_edges("check", after_check, ["refer", "agent"])
    builder.add_edge("refer", END)
    builder.add_conditional_edges("agent", after_agent, ["tools", *settled])
    builder.add_edge("tools", "agent")
    builder.add_edge("remember", END)
    return lambda: builder.compile(checkpointer=new_saver(), store=store)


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


def place(claim: dict[str, Any]) -> RunnableConfig:
    """Where a claim's progress is saved."""
    return {"configurable": {"thread_id": claim["thread_id"]}}


def clear_copy(claim: dict[str, Any], graph: ClaimGraph, thread_id: str) -> None:
    """Clear a finished copy's saved progress."""
    saver = graph.checkpointer
    if claim["evaluation_id"] is not None and isinstance(saver, BaseCheckpointSaver):
        saver.delete_thread(thread_id)


def run_thread(
    claim: dict[str, Any],
    graph: ClaimGraph,
    run_id: int | None,
    start: Command[Any] | InputAgentState | None,
) -> None:
    """Run a claim's graph on its thread, once."""
    claim_id, thread_id = claim["claim_id"], claim["thread_id"]
    try:
        # In a fresh context the graph starts its own run even inside the
        # dispatcher's, as Langfuse gives a trace its session only at the root.
        contextvars.Context().run(
            graph.invoke,
            start,
            thread(claim_id, thread_id, run_id),
            context=ClaimContext(
                claim_id, claim["policy_id"], claim["customer_id"], run_id
            ),
            durability="sync",
        )
    # Both carry on on the same thread.
    except (*BUSY, EmptyInputError):
        raise
    except Exception:
        clear_copy(claim, graph, thread_id)
        raise
    clear_copy(claim, graph, thread_id)


def with_note(claim: dict[str, Any], graph: ClaimGraph) -> Any:
    """What gives the agent the latest note on a claim, or None if its thread already
    has it. A thread that never paused, as its work failed, gets it as a message."""
    state = graph.get_state(place(claim))
    messages = state.values.get("messages", [])
    if not messages:
        return first_message(claim)
    if any(message.id == note_id(claim) for message in messages):
        return None
    note = {"content": note_text(claim["sent_back"][-1]), "id": note_id(claim)}
    if state.interrupts:
        return Command(resume={"note": note})
    return again(HumanMessage(**note))


def carry_on(claim: dict[str, Any], graph: ClaimGraph, run_id: int | None) -> None:
    """Carry on with a claim in progress from its last saved step, or from the note of
    the handler who sent it back. Without a note its state is loaded once, by the run
    itself: on Supabase a load is about three round trips."""
    start = with_note(claim, graph) if claim["sent_back"] else None
    try:
        run_thread(claim, graph, run_id, start)
    except EmptyInputError:
        # Nothing saved: the claim was stopped between `start_claim` and the
        # graph's first checkpoint. LangGraph refuses before it runs or saves
        # anything, so the thread starts afresh.
        run_thread(claim, graph, run_id, first_message(claim))


def pick_up(
    claim_id: str, graph: ClaimGraph, run_id: int | None, resuming: bool
) -> Callable[[], None] | None:
    """Take a claim, and return the work it needs: a waiting claim starts on a new
    thread, and one in progress or sent back goes on from where it got to. Return None
    if it needs none, or something else has it."""
    claim = api.get_claim(claim_id)
    status = claim["status"]
    try:
        if status == "waiting":
            claim = api.start_claim(claim_id, run_id)
            if resuming:
                api.claim_heard(claim_id)
            return partial(run_thread, claim, graph, run_id, first_message(claim))
        # A resume took the claim before it answered that it had.
        if status == "in_progress" and resuming:
            return partial(carry_on, claim, graph, run_id)
        if status in {"in_progress", "sent_back"}:
            claim = api.take_claim(claim_id, run_id, resuming=False)
            return partial(carry_on, claim, graph, run_id)
    except api.Refused as refused:
        if refused.status != HTTPStatus.CONFLICT:
            raise
        log.info(refused.detail)
    return None


def work_claim(
    claim_id: str, graph: ClaimGraph, run_id: int | None, resuming: bool = False
) -> Outcome:
    """Work one claim, unless something else is working it. This is all the dispatcher
    asks of the claim agent. A resume waits for the claim, as it has taken it."""
    with in_hand.hold(claim_id, wait=resuming) as held:
        work = pick_up(claim_id, graph, run_id, resuming) if held else None
        if work is None:
            log.info(f"{claim_id}: skipped, as there is nothing to do or it is in hand")
            return Outcome(f"{claim_id}: skipped", "in_progress")
        return attempt(claim_id, work, run_id)


def paused(claim: dict[str, Any], graph: ClaimGraph) -> bool:
    """Whether a claim's graph has stopped to wait for a handler's answer."""
    return bool(claim["thread_id"] and graph.get_state(place(claim)).interrupts)


def answered(claim_id: str, graph: ClaimGraph) -> dict[str, Any]:
    """Return a paused claim that a handler has signed off, or one they sent back, once
    it is ours to work. Otherwise raise CantResume."""
    claim = api.get_claim(claim_id)
    if not (claim["sign_off"] or claim["status"] == "sent_back"):
        raise CantResume(f"Claim {claim_id} has no answer from a handler")
    # LangGraph would work a thread with nothing saved from the start.
    if not paused(claim, graph):
        raise CantResume(f"Claim {claim_id} isn't paused for a handler")
    if claim["sign_off"]:
        return claim
    try:
        return api.take_claim(claim_id, resuming=True)
    except api.Refused as refused:
        if refused.status != HTTPStatus.CONFLICT:
            raise
        raise CantResume(refused.detail) from refused


def end_claim(claim: dict[str, Any], graph: ClaimGraph) -> None:
    """End the work on a paused claim a handler has signed off, once nothing else in
    this process is working it. The sign-off paid it."""
    claim_id = claim["claim_id"]
    signed: Command[Any] = Command(resume=claim["sign_off"])
    with in_hand.hold(claim_id, wait=True):
        attempt(claim_id, partial(run_thread, claim, graph, None, signed), None)


def attempt(claim_id: str, work: Callable[[], None], run_id: int | None) -> Outcome:
    """Work an attempt at a claim, and record the time it took.

    A busy provider, or a round that has ended, is raised, with the claim still in
    progress. Any other failure is a failed attempt: the claim goes back in the queue,
    or is left for a handler after its second failure, and the failure is the outcome.
    An attempt that didn't fail leaves the claim alone, since a handler may have sent it
    back in the meantime, and something else may be working it.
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
    if error and claim["status"] == "in_progress":
        error = shorten("error", error)
        claim = api.release_claim(claim_id, error)
        where = (
            "back in the queue"
            if claim["status"] == "waiting"
            else "left for a handler"
        )
        line = f"{claim_id}: failed ({error}), {where}"
    elif claim["decision"] is not None:
        line = outcome(claim)
    elif error:
        line = f"{claim_id}: failed ({shorten('error', error)})"
    else:
        line = f"{claim_id}: sent back by a handler"
    log.info(line)
    return Outcome(line, claim["status"])
