"""The dispatcher: up to N claim agents at once, and no model.

A LangGraph graph in the shape of the Week 2 Day 4 lab. It saves nothing of its
own: each claim saves its own progress, and the next dispatch finishes what a
stopped one left.
"""

import logging
import operator
from collections.abc import Callable
from typing import Annotated, Any, TypedDict

from langgraph.errors import NodeError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import RetryPolicy, Send

from agent import api
from agent.harness import BUSY, ClaimGraph, work_claim

log = logging.getLogger(__name__)

# A claim that finds the provider busy waits 5, 10 and 20 seconds between its tries.
TRIES = 4
FIRST_WAIT = 5.0


class Dispatch(TypedDict):
    """What the dispatcher keeps for one run."""

    claims: list[str]
    # Each claim agent adds the claim it has finished with.
    results: Annotated[list[str], operator.add]


class Task(TypedDict):
    """What each claim agent is sent."""

    claim_id: str


def fan_out(state: Dispatch) -> list[Send]:
    """Send each claim to a claim agent."""
    return [Send("work_claim", Task(claim_id=claim)) for claim in state["claims"]]


def leave_claim(state: Task, error: NodeError) -> dict[str, list[str]]:
    """Leave a claim in progress for the next dispatch, when its tries run out. One
    refused because its round has ended wasn't reached, so the run ends as stopped."""
    if isinstance(error.error, api.Stopped):
        log.info(f"{state['claim_id']}: not worked ({error.error})")
        return {"results": []}
    log.warning(f"{state['claim_id']}: left in progress ({error.error!r})")
    return {"results": [state["claim_id"]]}


def dispatcher(
    new_graph: Callable[[], ClaimGraph], run_id: int | None, resuming: bool
) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Build the dispatcher for one run, or for claims worked outside any run."""

    def list_claims(state: Dispatch) -> dict[str, list[str]]:
        """The claims to work in this run."""
        if run_id is None:
            return {"claims": state["claims"]}
        return {"claims": api.list_run_claims(run_id)}

    def work(state: Task) -> dict[str, list[str]]:
        """Work a claim, and once more if it fails and goes back in the queue."""
        claim_id = state["claim_id"]
        while True:
            ended = work_claim(claim_id, new_graph(), run_id, resuming)
            if ended.status != "waiting":
                break
        return {"results": [claim_id]}

    waits = RetryPolicy(max_attempts=TRIES, initial_interval=FIRST_WAIT, retry_on=BUSY)
    builder = StateGraph(Dispatch)
    builder.add_node("list_claims", list_claims)
    builder.add_node(
        "work_claim",
        work,
        retry_policy=waits,
        error_handler=leave_claim,  # pyright: ignore[reportArgumentType]
    )
    builder.add_edge(START, "list_claims")
    builder.add_conditional_edges("list_claims", fan_out, ["work_claim"])
    builder.add_edge("work_claim", END)
    return builder.compile()


def dispatch(
    new_graph: Callable[[], ClaimGraph],
    agents: int,
    run_id: int | None,
    claims: list[str],
    *,
    resuming: bool = False,
) -> bool:
    """Work a run's claims, or the claims given outside a run, with up to `agents`
    at once. Return whether every claim was reached. A resume has already taken the
    claim it gives."""
    graph = dispatcher(new_graph, run_id, resuming)
    listed: list[str] | None = None
    reached: list[str] = []
    start = {"claims": claims, "results": []}
    try:
        for update in graph.stream(
            start, {"max_concurrency": agents}, stream_mode="updates"
        ):
            for change in update.values():
                listed = change.get("claims", listed)
                reached += change.get("results", [])
    # Once every claim is done with, LangGraph raises the first error again, even
    # though `leave_claim` has dealt with it. The updates say how far the run got.
    except Exception as error:
        log.warning(f"The dispatcher raised {type(error).__name__}")
    return listed is not None and set(listed) == set(reached)
