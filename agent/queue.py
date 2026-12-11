"""The UnderCover Agent's queue agent, which plans the queue and hands out claims."""

from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Literal

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentState,
    ModelCallLimitMiddleware,
    hook_config,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.runtime import Runtime
from pydantic import BaseModel

from agent import main
from agent.main import Middleware, request, resilience

# How often the agent is sent back to work missed claims before it may stop.
MAX_NUDGES = 3
QUEUE_MODEL_CALLS = 400


class Todo(BaseModel):
    content: str
    status: Literal["pending", "in_progress", "completed", "left_for_handler"]


@dataclass
class QueueRun:
    """One run of the queue: its cap and the claims it has taken on."""

    run_id: int
    cap: int
    claim_llm: Callable[[str], BaseChatModel | None]
    worked: set[str] = field(default_factory=set)
    lock: Lock = field(default_factory=Lock)

    def left(self) -> str:
        if self.cap == 0:
            return "This run has no cap."
        return f"You may work {self.cap - len(self.worked)} more claims in this run."

    def missed(self) -> list[str]:
        """Return the waiting claims this run should still work."""
        claims = request("GET", "/api/claims")
        waiting = [c["claim_id"] for c in claims if c["status"] == "waiting"]
        if self.cap == 0:
            return waiting
        retries = [c for c in waiting if c in self.worked]
        fresh = [c for c in waiting if c not in self.worked]
        return retries + fresh[: self.cap - len(self.worked)]


def queue_tools(run: QueueRun) -> list[Any]:
    """Return the queue agent's tools, bound to this run."""

    @tool
    def list_waiting_claims() -> str:
        """List the waiting claims, oldest first, and how many this run may work."""
        claims = request("GET", "/api/claims")
        lines = [
            f"{c['claim_id']} | {c['claim_type']} | ${c['amount_claimed']:,.2f} | "
            f"submitted {c['submitted_on']} | {c['summary']}"
            + (
                " | failed once, back in the queue"
                if c["claim_id"] in run.worked
                else ""
            )
            for c in sorted(claims, key=lambda c: c["submitted_on"])
            if c["status"] == "waiting"
        ]
        return "\n".join([*lines, run.left()]) if lines else "No claims are waiting."

    @tool
    def write_todos(todos: list[Todo]) -> str:
        """Replace the run's to-do list, which the team watches, with the whole list."""
        body = {"todos": [t.model_dump() for t in todos]}
        request("PUT", f"/api/runs/{run.run_id}/todos", body)
        return f"The to-do list has {len(todos)} items."

    @tool
    def work_claim(claim_id: str) -> str:
        """Hand one claim to a claim agent, and get its outcome back in one line."""
        # Claims are worked one at a time, even if the model asks for several at once.
        with run.lock:
            if claim_id not in run.worked:
                if run.cap and len(run.worked) >= run.cap:
                    return (
                        f"The cap of {run.cap} claims for this run is reached. "
                        f"Leave {claim_id} waiting."
                    )
                run.worked.add(claim_id)
            return main.work_claim(claim_id, run.claim_llm(claim_id))

    return [list_waiting_claims, write_todos, work_claim]


class CheckForMissedClaims(Middleware):
    """Send the agent back to work if it stops with claims still to work."""

    def __init__(self, run: QueueRun) -> None:
        super().__init__()
        self.run = run
        self.nudges = 0

    @hook_config(can_jump_to=["model"])
    def after_model(
        self, state: AgentState[Any], runtime: Runtime[Any]
    ) -> dict[str, Any] | None:
        last = state["messages"][-1]
        if not isinstance(last, AIMessage) or last.tool_calls:
            return None
        missed = self.run.missed()
        if not missed or self.nudges >= MAX_NUDGES:
            return None
        self.nudges += 1
        message = (
            "Before you finish: these waiting claims are still to be worked in this "
            f"run: {', '.join(missed)}. Work them with work_claim, update the to-do "
            "list, then write the summary again."
        )
        return {"messages": [HumanMessage(message)], "jump_to": "model"}


def run_queue(
    cap: int,
    thread_id: str,
    llm: BaseChatModel | None = None,
    claim_llm: Callable[[str], BaseChatModel | None] = lambda _: None,
    report: Callable[[str], None] = print,
) -> str:
    """Work the queue, up to `cap` claims (0 for all), and return the summary."""
    instructions = request("GET", "/api/instructions/queue")["text"]
    run = QueueRun(request("POST", "/api/runs", {"cap": cap})["run_id"], cap, claim_llm)
    tools = queue_tools(run)
    limit: Middleware = ModelCallLimitMiddleware(run_limit=QUEUE_MODEL_CALLS)
    agent = create_agent(
        llm or main.model(),
        tools=tools,
        system_prompt=instructions,
        middleware=[*resilience(tools), limit, CheckForMissedClaims(run)],
    )
    summary = "The run stopped before the agent wrote a summary."
    try:
        for update in agent.stream(
            {"messages": [{"role": "user", "content": "Please work the queue."}]},
            config={"configurable": {"thread_id": thread_id}},
            stream_mode="updates",
        ):
            for message in (update.get("tools") or {}).get("messages", []):
                if isinstance(message, ToolMessage) and message.name == "work_claim":
                    report(message.text)
            for message in (update.get("model") or {}).get("messages", []):
                if isinstance(message, AIMessage) and not message.tool_calls:
                    summary = message.text
    finally:
        request("POST", f"/api/runs/{run.run_id}/finish", {"summary": summary})
    return summary
