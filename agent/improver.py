"""The improver: an agent that improves the claim agent, one round at a time, as in our
team's lab (`labs/week2day5.ipynb`).

It follows a recipe, which is data it can propose to change. Each proposal pauses it
until a handler approves or rejects it, and its progress is saved, so a round can wait
through a restart. The backend keeps the scores, the rule, the spending limit and what
is allowed.
"""

import contextvars
import json
import logging
import re
from collections.abc import Callable
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    HumanInTheLoopMiddleware,
    ModelCallLimitMiddleware,
    hook_config,
)
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langchain_core.tools import BaseTool, tool
from langgraph.runtime import Runtime
from langgraph.types import Command

from agent import api, improver_api
from agent.harness import Saver, ask, model, trace

log = logging.getLogger(__name__)

# For a whole round, through every approval. A round without a rejection takes five.
ROUND_MODEL_CALLS = 20
# It writes out the claim agent's whole instructions, which takes a while.
MODEL_TIMEOUT = 300
MODEL_RETRIES = 3
SAVED = "Saved as"
LOST = (
    "The improver's progress was only kept in memory, and was lost when its service "
    "restarted."
)

INSTRUCTIONS = """You improve the configuration of UnderCover's claim agent, an AI \
agent that decides travel insurance claims: its instructions, its model and its \
reasoning effort.

## Your goal

A version of the claim agent that agrees with our handlers more often, explains its \
decisions on the grounds they would give, or costs less or takes less time, without \
getting worse at the rest. It is judged on held-out claims you never see, so a change \
only helps if it holds for claims in general.

## What the claim agent works from

- Its instructions. Our code adds the contents of the policy wording and the claims \
manual to their end, so leave those out of a change.
- `search_documents` and `read_section`, for both documents.
- `lookup_term`, `describe_fields`, `get_plan`, `get_claim_rules` and \
`search_reference_data`, for our definitions, our plans, the rules for every claim and \
facts from outside, such as storms and strikes.
- The claim, the customer's policy with its plan, and the customer's earlier claims.
- `calculate_payout`, which works out a payout by our rules from the covered lines it \
is given. An approval must record that payout.
- `search_memory`, for what we remember of the customer's earlier claims. It never has \
this in an evaluation.
- It never sees our handlers' decisions, the judge's grades or your notes.

## What to know about your work

- `propose_change` takes the claim agent's complete instructions, not only what \
changes. They never name a claim.
- A handler reads every proposal, and may reject it with a reason. Take the reason \
into account and propose again.
- One change is tested in each round, and our code decides whether it is kept.
- You are done when the round has a new recipe, or when you have nothing worth \
proposing.

Follow your recipe one step at a time.

# Your recipe

{recipe}
"""


class RoundInHand:
    """A stretch of the improver's work on a round, between two waits for a handler."""

    def __init__(
        self, work: dict[str, Any], evaluate: Callable[[dict[str, Any], str], bool]
    ) -> None:
        self.work = work
        self.round_id: int = work["round_id"]
        self.left: float = work["left"]
        self.evaluate = evaluate

    def evaluate_all(self, sets: list[str]) -> None:
        """Run evaluations one after another, until one is cut short. The backend knows
        how far they got, so it decides what that means."""
        for claim_set in sets:
            try:
                if not self.evaluate(self.work, claim_set):
                    return
            except api.Stopped as stopped:
                log.info(f"Round {self.round_id}: {stopped}")
                return

    def refuse_change(
        self, args: dict[str, Any], messages: list[AnyMessage]
    ) -> str | None:
        """Why a change can't go to a handler, if it can't."""
        if saved_already("propose_change", messages):
            return "This round has already tested a change. Go on with your recipe."
        chosen, effort = args.get("model"), args.get("reasoning_effort")
        allowed = {m["model"]: m["reasoning_efforts"] for m in self.work["models"]}
        if effort not in allowed.get(chosen, []):
            return (
                f"{chosen} at {effort} isn't allowed. Choose from the models allowed."
            )
        if re.search(r"\bCLM-\d+", str(args.get("instructions"))):
            return "The instructions name a claim. Write what holds for any claim."
        return empty(args, "instructions", "reason")

    def tools(self) -> list[BaseTool]:
        """The improver's four tools, with the names its recipe uses."""

        @tool
        def read_results() -> str:
            """Read the current version of the claim agent's configuration, its scores,
            its mistakes and weakest explanations on the evaluation set, the earlier
            rounds, the objectives, the budget and the models allowed."""
            return json.dumps(improver_api.get_improver_view(self.round_id), indent=2)

        @tool(parse_docstring=True)
        def propose_change(
            instructions: str,
            model: str,
            reasoning_effort: str,
            reason: str,
            runtime: ToolRuntime,
        ) -> str:
            """Propose a new version of the claim agent's configuration. A handler
            reviews it before it's saved.

            Args:
                instructions: The claim agent's complete instructions
                model: One of the models allowed
                reasoning_effort: A reasoning effort allowed for that model
                reason: Why this change should improve the scores
            """
            change = {
                "instructions": instructions,
                "model": model,
                "reasoning_effort": reasoning_effort,
                "reason": reason,
            }
            refused = self.refuse_change(change, runtime.state["messages"])
            version = self.work["version"]
            return refused or f"{SAVED} version {version}. Run the evaluation next."

        @tool
        def run_evaluation() -> str:
            """Run the newest version once on the evaluation set and twice on the
            held-out set, then keep it or roll it back."""
            try:
                plan = improver_api.check_evaluations(self.round_id)
            except api.Refused as refused:
                return refused.detail
            verdict = plan["verdict"]
            if verdict is None:
                # In a fresh context, as LangGraph would otherwise save the
                # dispatcher's steps in the improver's own thread.
                contextvars.Context().run(self.evaluate_all, plan["sets"])
                verdict = improver_api.settle_round(self.round_id)
            self.left = verdict["left"]
            return json.dumps(verdict, indent=2)

        @tool(parse_docstring=True)
        def propose_recipe(recipe: str, reason: str, runtime: ToolRuntime) -> str:
            """Propose a new version of your recipe for improving the claim agent. A
            handler reviews it before it's saved.

            Args:
                recipe: The complete new recipe
                reason: What this round showed, and why the new recipe should lead to
                    better changes
            """
            refused = refuse_recipe(
                {"recipe": recipe, "reason": reason}, runtime.state["messages"]
            )
            return refused or f"{SAVED} recipe version {self.work['latest_recipe']}."

        return [read_results, propose_change, run_evaluation, propose_recipe]


def saved_already(name: str, messages: list[AnyMessage]) -> bool:
    """Whether a handler has approved one of these in this round."""
    return any(
        isinstance(m, ToolMessage)
        and m.name == name
        # A rejection is an error, whatever its reason says.
        and m.status == "success"
        and m.text.startswith(SAVED)
        for m in messages
    )


def empty(args: dict[str, Any], *names: str) -> str | None:
    """Say what a proposal leaves out."""
    left_out = [name for name in names if not str(args.get(name) or "").strip()]
    return f"Give the {' and the '.join(left_out)} too." if left_out else None


def refuse_recipe(args: dict[str, Any], messages: list[AnyMessage]) -> str | None:
    """Why a recipe can't go to a handler, if it can't."""
    if saved_already("propose_recipe", messages):
        return "This round has already saved a new recipe, so you are done."
    return empty(args, "recipe", "reason")


class Spending(AgentMiddleware[AgentState[Any], None, Any]):
    """Records what each of the improver's calls cost, and ends its work once the round
    has spent its limit."""

    def __init__(self, hand: RoundInHand) -> None:
        super().__init__()
        self.hand = hand

    @hook_config(can_jump_to=["end"])
    def before_model(
        self, state: AgentState[Any], runtime: Runtime[None]
    ) -> dict[str, Any] | None:
        if self.hand.left > 0:
            return None
        spent = AIMessage("The round has spent its limit.")
        return {"jump_to": "end", "messages": [spent]}

    def after_model(self, state: AgentState[Any], runtime: Runtime[None]) -> None:
        usage = state["messages"][-1].response_metadata.get("token_usage") or {}
        self.hand.left = improver_api.record_improver_call(self.hand.round_id, usage)


def approval(hand: RoundInHand) -> HumanInTheLoopMiddleware[Any, None, Any]:
    """Pause for a handler on the two propose tools. A proposal that isn't allowed goes
    back to the improver instead: its tool runs, and says why. LangGraph asks `when`
    again on the way out of a pause, so it looks only at what doesn't change."""
    return HumanInTheLoopMiddleware(
        interrupt_on={
            "propose_change": {
                "allowed_decisions": ["approve", "reject"],
                "when": lambda request: (
                    hand.refuse_change(
                        request.tool_call["args"], request.state["messages"]
                    )
                    is None
                ),
            },
            "propose_recipe": {
                "allowed_decisions": ["approve", "reject"],
                "when": lambda request: (
                    refuse_recipe(request.tool_call["args"], request.state["messages"])
                    is None
                ),
            },
        }
    )


def make_improver(hand: RoundInHand, saver: Saver) -> Any:
    """Build the improver with its round's recipe."""
    llm = model(
        hand.work["improver"],
        timeout=MODEL_TIMEOUT,
        max_retries=MODEL_RETRIES,
        # A reply never holds two proposals.
        model_kwargs={"parallel_tool_calls": False},
    )
    # After a model call these run last to first, each a step of its own, so a call is
    # recorded once, before any pause.
    middleware: list[AgentMiddleware[Any, Any, Any]] = [
        approval(hand),
        ModelCallLimitMiddleware(thread_limit=ROUND_MODEL_CALLS),
        Spending(hand),
    ]
    return create_agent(
        model=llm,
        tools=hand.tools(),
        system_prompt=INSTRUCTIONS.format(recipe=hand.work["recipe"]),
        middleware=middleware,
        checkpointer=saver,
    )


def answer(decision: dict[str, Any]) -> Command[Any]:
    """A handler's decision, as the paused improver takes it."""
    if decision["decision"] == "approved":
        return Command(resume={"decisions": [{"type": "approve"}]})
    rejected = {"type": "reject", "message": decision["reason"]}
    return Command(resume={"decisions": [rejected]})


def carry_on(hand: RoundInHand, saver: Saver, decision: dict[str, Any] | None) -> None:
    """Work a round until it waits for a handler or ends."""
    round_id, thread_id = hand.round_id, hand.work["thread_id"]
    tag = f"round-{round_id}"
    config = {
        **trace(f"Improver round {round_id}", thread_id, [tag]),
        "configurable": {"thread_id": thread_id},
    }
    start: Any = ask("Please carry out one round of your recipe.")
    if decision is None:
        hand.evaluate_all(hand.work["sets"])
        if hand.work["sets"]:
            hand.work = improver_api.start_improving(round_id)
            hand.left = hand.work["left"]
        if hand.work["stage"] == "stopped":
            return
    improver = make_improver(hand, saver)
    if decision is not None:
        start = answer(decision)
        if not improver.get_state(config).next:
            improver_api.finish_round(round_id, "stopped", LOST)
            return
    result = improver.invoke(start, config, durability="sync")
    if "__interrupt__" in result:
        (asked,) = result["__interrupt__"][0].value["action_requests"]
        kind = "change" if asked["name"] == "propose_change" else "recipe"
        improver_api.record_proposal(round_id, {**asked["args"], "kind": kind})
        return
    improver_api.finish_round(round_id, "finished", None)
    saver.delete_thread(thread_id)


def work_round(
    work: dict[str, Any],
    evaluate: Callable[[dict[str, Any], str], bool],
    new_saver: Callable[[], Saver],
    decision: dict[str, Any] | None,
) -> None:
    """Carry on with a round, from its start or from a handler's decision, and stop it
    if the improver fails."""
    hand = RoundInHand(work, evaluate)
    try:
        carry_on(hand, new_saver(), decision)
    except api.Stopped as stopped:
        log.info(f"Round {hand.round_id}: {stopped}")
    # Whatever it is, the round must not be left looking as if it were working.
    except Exception as error:
        log.exception(f"Round {hand.round_id} failed")
        note = f"The improver failed ({type(error).__name__})."
        improver_api.finish_round(hand.round_id, "stopped", note)
