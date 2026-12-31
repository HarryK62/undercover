"""The Copilot's tools. Each works as the handler who asked, through our app or the
context layer, and shows in the sidebar as a card while it works and when it ends."""

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from langchain.tools import ToolRuntime, tool
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from langgraph.prebuilt import ToolNode
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command
from pydantic import BaseModel, Field

from agent import api, copilot_context, harness, memory
from agent.copilot_api import App
from agent.tools import Benefit, Line

log = logging.getLogger(__name__)

# How often to look whether some work has ended, and how long a turn may wait in all.
LOOK_EVERY = 5.0
LONGEST_WAIT = 15 * 60
# What a card shows of a tool's answer, and of its main input.
RESULT_LENGTH = 1500
ABOUT_LENGTH = 80
# The first of the success criteria we agreed for the pilot. The second's target is the
# accuracy floor in the settings, and the third's is every payout over the limit.
STRAIGHT_THROUGH = 0.7
UNKNOWN = (
    "Our app couldn't be reached, or stopped answering ({error}), so this may or may "
    "not have gone through. Look before you do it again."
)
WITHHELD = (
    "The security check flagged this claim, so its story and documents aren't shown to "
    "you. The handler can read them on the claim's page."
)

Kind = Literal["claims", "customers", "context", "work", "memory", "action"]


@dataclass
class TurnContext:
    """What the graph and its tools work with in one turn. It holds the handler's
    sign-in, so it is never part of the state, which is saved."""

    app: App
    handler: dict[str, Any]
    # What is left of the turn's waiting, in seconds.
    wait_left: float = LONGEST_WAIT


Turn = ToolRuntime[TurnContext]


def claim_for_copilot(claim: dict[str, Any]) -> dict[str, Any]:
    """A claim as the Copilot sees it. One the security check flagged comes without the
    customer's own words, which hold an instruction for a model."""
    # Once a handler has decided it, the check's own decision is kept beside theirs.
    kept = claim["amendment"]
    decision = kept["decision"] if kept else claim["decision"]
    if not decision or decision["decided_by"] != harness.CHECK:
        return claim
    hidden = {"story", "documents"}
    shown = {name: value for name, value in claim.items() if name not in hidden}
    return {**shown, "withheld": WITHHELD}


def needs_a_handler(claims: list[dict[str, Any]]) -> dict[str, Any]:
    """The queue's claims that wait for a person, worked out here, not by the model."""

    def those(which: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
        shown = ("claim_id", "customer_name", "summary", "payout")
        return [
            {name: claim[name] for name in shown} for claim in claims if which(claim)
        ]

    return {
        "payouts_held_for_sign_off": those(
            lambda claim: claim["status"] == "awaiting_signoff"
        ),
        "referred_to_a_handler": those(lambda claim: claim["decision"] == "refer"),
        "left_for_a_handler": those(lambda claim: claim["status"] == "needs_handler"),
        "sent_back_and_not_worked_yet": those(
            lambda claim: claim["status"] == "sent_back"
        ),
    }


def retried[T](read: Callable[[], T]) -> T:
    """Do a read, trying again when our app can't be reached."""
    for again in range(harness.RETRIES):
        try:
            return read()
        except httpx.TransportError as error:
            log.warning(f"The app couldn't be reached: {type(error).__name__}")
            time.sleep(harness.RETRY_DELAY * 2**again)
    return read()


def wait_for(turn: TurnContext, run_id: int) -> dict[str, Any]:
    """Wait for a run to end, for as long as the turn may still wait. Return the run,
    which may still be going."""
    while True:
        run = retried(lambda: turn.app.get_run(run_id))
        if run["status"] != "running" or turn.wait_left <= 0:
            return run
        pause = min(LOOK_EVERY, turn.wait_left)
        time.sleep(pause)
        turn.wait_left -= pause


def agents_for(app: App, agents: int | None) -> int:
    """How many claim agents to use: what the handler said, or our settings."""
    return agents if agents is not None else app.get_settings()["agents"]


def still_going(run: dict[str, Any]) -> str:
    where = "the queue page" if run["kind"] == "dispatch" else "the Scoreboard"
    return f"Run {run['run_id']} is still going. The handler can follow it on {where}."


def evaluation_of(app: App, run_id: int) -> dict[str, Any] | None:
    found = [run for run in app.list_evaluations() if run["run_id"] == run_id]
    return found[0] if found else None


def how_it_went(app: App, run: dict[str, Any]) -> dict[str, Any]:
    """What a run that has ended came to."""
    if run["kind"] == "evaluation":
        return {"evaluation": evaluation_of(app, run["run_id"])}
    latest = app.get_latest_dispatch()
    ours = latest is not None and latest["run_id"] == run["run_id"]
    return {
        "dispatch": {**run, "summary": latest["summary"], "cost": latest["cost"]}
        if latest and ours
        else run,
        "needs_a_handler": needs_a_handler(app.list_claims()),
    }


def percent(share: float) -> str:
    return f"{share * 100:.1f}".removesuffix(".0") + "%"


@dataclass(frozen=True)
class Criterion:
    """One of the success criteria, with its target, its figure and whether it's met."""

    name: str
    target: str
    figure: str
    met: bool


def measured(scores: dict[str, float], floor: float) -> list[Criterion]:
    """The first two criteria, from a whole held-out evaluation's own measures."""
    straight, accuracy = scores["straight_through"], scores["accuracy"]
    return [
        Criterion(
            "Handled straight through",
            f"At least {percent(STRAIGHT_THROUGH)}",
            percent(straight),
            straight >= STRAIGHT_THROUGH,
        ),
        Criterion(
            "Accuracy",
            f"At least {percent(floor)}",
            percent(accuracy),
            accuracy >= floor,
        ),
    ]


def over_limit(counted: dict[str, int]) -> Criterion:
    paid, signed = counted["paid"], counted["signed_off"]
    figure = f"{signed} of {paid} signed off" if paid else "None paid over the limit"
    target = "Every one signed off by a handler"
    return Criterion("Payouts over the limit", target, figure, signed == paid)


def table(criteria: list[Criterion]) -> str:
    """The criteria as a markdown table, ready to show."""
    rows = [
        f"| {each.name} | {each.target} | {each.figure} | {'Yes' if each.met else 'No'}"
        " |"
        for each in criteria
    ]
    head = ["| Criterion | Target | Figure | Met |", "| --- | --- | --- | --- |"]
    return "\n".join([*head, *rows])


def why_no_figures(run: dict[str, Any]) -> str | None:
    """Why an evaluation gives no figures, if it doesn't."""
    if run["status"] == "running":
        return still_going(run)
    if run["status"] == "stopped":
        reason = run["stop_reason"] or "It didn't finish."
        return f"The evaluation stopped before the end. {reason}"
    return None


def success_criteria(turn: TurnContext) -> dict[str, Any]:
    """Evaluate the whole held-out set and check each criterion against its target, or
    say why the first two have no figures. Every figure is worked out here."""
    app = turn.app
    settings = app.get_settings()
    answer: dict[str, Any] = {}
    found: list[Criterion] = []
    try:
        started = app.start_evaluation("held_out", False, settings["agents"])
    except api.Refused as refused:
        why = f"The evaluation didn't start. {refused.detail}"
    else:
        run = wait_for(turn, started["run_id"])
        answer["evaluation"] = run["run_id"]
        why = why_no_figures(run)
        if why is None:
            ended = retried(lambda: evaluation_of(app, run["run_id"]))
            assert ended is not None  # noqa: S101
            found = measured(ended["scores"], settings["accuracy_floor"])
    counted = retried(app.get_payouts_over_limit)
    criteria = [*found, over_limit(counted)]
    answer["table"] = table(criteria)
    if not counted["paid"]:
        answer["third_criterion"] = (
            "Met, as no payout over the approval limit has been paid yet."
        )
    if why:
        return {**answer, "no_figures_for_the_first_two": why, "all_three_met": None}
    met = all(each.met for each in criteria)
    return {**answer, "all_three_met": met}


@tool
def list_claims(runtime: Turn) -> str:
    """List the claims in the queue with where each stands, and which need a handler:
    payouts held for sign-off, claims referred or left for a handler, and claims sent
    back that the agent hasn't worked yet."""
    claims = runtime.context.app.list_claims()
    return json.dumps({"needs_a_handler": needs_a_handler(claims), "queue": claims})


@tool
def get_claim(claim_id: str, runtime: Turn) -> str:
    """Get a claim in full: its story, items, documents, decision, payout and payment,
    and any decision sent back with its note."""
    return json.dumps(claim_for_copilot(runtime.context.app.get_claim(claim_id)))


@tool
def list_steps(claim_id: str, runtime: Turn) -> str:
    """List the steps the claim agent took on a claim: what it looked up, what was
    refused and what it said."""
    shown = ("kind", "content", "created_at")
    steps = runtime.context.app.list_steps(claim_id)
    return json.dumps([{name: step[name] for name in shown} for step in steps])


@tool
def get_policy(policy_id: str, runtime: Turn) -> str:
    """Get a policy: its plan with its limits, add-ons, dates, trip and travelers."""
    return json.dumps(runtime.context.app.get_policy(policy_id))


@tool
def find_customers(name: str, runtime: Turn) -> str:
    """Find customers by part of their name, each with their policies, their earlier
    claims and their claims in the queue."""
    return json.dumps(runtime.context.app.find_customers(name))


@tool
def get_customer(customer_id: str, runtime: Turn) -> str:
    """Get a customer by id, with their policies, their earlier claims and their claims
    in the queue."""
    return json.dumps(runtime.context.app.get_customer(customer_id))


@tool
def get_latest_dispatch(runtime: Turn) -> str:
    """Get the latest dispatch of the queue, with its claims, cost and summary."""
    return json.dumps(runtime.context.app.get_latest_dispatch())


@tool
def list_evaluations(runtime: Turn) -> str:
    """List the evaluations of the claim agent, newest first, with their measures."""
    return json.dumps(runtime.context.app.list_evaluations())


@tool
def get_settings(runtime: Turn) -> str:
    """Get the settings: the approval limit, our objectives (the floors), and how many
    claim agents to use."""
    return json.dumps(runtime.context.app.get_settings())


@tool
def start_dispatch(agents: int | None, runtime: Turn) -> str:
    """Start the agent working the queue, with this many claim agents, or null for the
    number in our settings. It answers at once with the run, which goes on working."""
    app = runtime.context.app
    return json.dumps(app.start_dispatch(agents_for(app, agents)))


@tool
def start_evaluation(
    claim_set: Literal["evaluation", "held_out"],
    tiny: bool,
    agents: int | None,
    runtime: Turn,
) -> str:
    """Start an evaluation of the claim agent on one of our labeled sets, whole or only
    its five tiny claims, with this many claim agents, or null for the number in our
    settings. It answers at once with the run, which goes on working."""
    app = runtime.context.app
    return json.dumps(app.start_evaluation(claim_set, tiny, agents_for(app, agents)))


@tool
def wait_for_run(run_id: int, runtime: Turn) -> str:
    """Wait for a dispatch or an evaluation to finish, and get how it went. After a
    dispatch this includes what needs a handler. Call it once: it does the waiting."""
    turn = runtime.context
    run = wait_for(turn, run_id)
    if run["status"] == "running":
        return json.dumps({"still_going": still_going(run)})
    return json.dumps(retried(lambda: how_it_went(turn.app, run)))


@tool
def send_back_claim(claim_id: str, note: str, runtime: Turn) -> str:
    """Send a payout held for sign-off back to the claim agent to decide again, with a
    note that says what to look at. The note goes in the handler's name."""
    app = runtime.context.app
    return json.dumps(claim_for_copilot(app.send_back_claim(claim_id, note)))


@tool
def check_success_criteria(runtime: Turn) -> str:
    """Check the three success criteria we agreed for the pilot. It starts an evaluation
    of the whole held-out set, waits for it, which takes several minutes, and gives a
    table with every figure worked out."""
    return json.dumps(success_criteria(runtime.context))


@tool
def sign_off(claim_id: str) -> str:
    """Sign off a held payout, which pays it. The handler sees a card with the claim and
    the amount, and nothing is paid unless they confirm it there, so don't ask them to
    confirm first. One at a time."""
    raise NotImplementedError("The graph does this once the handler has confirmed")


class LineChange(BaseModel):
    """A line of the calculation to lower or leave out."""

    line: int = Field(description="The line's number in the claim's to_amend")
    amount: float = Field(description="What it should pay instead: 0 leaves it out")


@tool
def amend_payout(claim_id: str, changes: list[LineChange], reason: str) -> str:
    """Approve a payout as the handler wants it, with lines of its calculation lowered
    or left out, which pays it. It works on a claim whose to_amend isn't null: a payout
    held for sign-off, or a claim the agent worked out and then referred, which can also
    be approved as it was worked out, with no changes. Our app works out the new payout.
    The reason goes on the claim's record in the handler's name, so it is theirs. The
    handler sees a card with the old and new payouts, and nothing is paid unless they
    confirm it there, so don't ask them to confirm first. One at a time."""
    raise NotImplementedError("The graph does this once the handler has confirmed")


@tool
def approve_claim(  # noqa: PLR0913, PLR0917
    claim_id: str,
    benefit: Benefit,
    lines: list[Line],
    paid_by_others: float,
    section: str,
    reason: str,
) -> str:
    """Approve a claim the agent referred, as the handler decided, which pays it. Our
    app works out the payout from what is covered, with our limits and deductible. For a
    claim whose to_amend isn't null, a senior handler can use amend_payout instead. The
    handler sees a card with the calculation, and nothing is paid unless they confirm it
    there, so don't ask them to confirm first. One at a time.

    Args:
        claim_id: The claim
        benefit: The benefit it is paid under
        lines: What the handler covers, one line for each item or expense on the claim,
            with the rest left out
        paid_by_others: Anything a carrier, hotel or other party has paid or refunded
            for the same loss, or 0
        section: The section of the policy wording it relies on, such as 3. Trip Delay
        reason: Why, in the handler's own words. It goes on record in their name
    """
    raise NotImplementedError("The graph does this once the handler has confirmed")


@tool
def decline_claim(claim_id: str, section: str, reason: str) -> str:
    """Decline a claim the agent referred, as the handler decided. The handler sees a
    card, and nothing is recorded unless they confirm it there, so don't ask them to
    confirm first. One at a time.

    Args:
        claim_id: The claim
        section: The section of the policy wording it relies on, such as an exclusion
        reason: Why, in the handler's own words. It goes on record in their name
    """
    raise NotImplementedError("The graph does this once the handler has confirmed")


KINDS: dict[str, Kind] = {
    "list_claims": "claims",
    "get_claim": "claims",
    "list_steps": "claims",
    "get_policy": "customers",
    "find_customers": "customers",
    "get_customer": "customers",
    "get_latest_dispatch": "work",
    "list_evaluations": "work",
    "get_settings": "work",
    "wait_for_run": "work",
    memory.TOOL: "memory",
    "start_dispatch": "action",
    "start_evaluation": "action",
    "send_back_claim": "action",
    "check_success_criteria": "action",
    "sign_off": "action",
    "amend_payout": "action",
    "approve_claim": "action",
    "decline_claim": "action",
}
# The tools that decide a claim, which the graph runs once the handler has confirmed.
DECIDING: list[BaseTool] = [sign_off, amend_payout, approve_claim, decline_claim]
OURS: list[BaseTool] = [
    list_claims,
    get_claim,
    list_steps,
    get_policy,
    find_customers,
    get_customer,
    get_latest_dispatch,
    list_evaluations,
    get_settings,
    start_dispatch,
    start_evaluation,
    wait_for_run,
    send_back_claim,
    check_success_criteria,
]


def shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def about(arguments: dict[str, Any]) -> str:
    """A tool's main input, in a few words."""

    def lines(value: list[Any]) -> str:
        return f"{len(value)} line{'' if len(value) == 1 else 's'}"

    words = {
        "agents": lambda value: f"{value} agents",
        "run_id": lambda value: f"run {value}",
        "number": lambda value: f"section {value}",
        "changes": lines,
        "lines": lines,
        "benefit": lambda value: str(value).replace("_", " "),
        "paid_by_others": lambda value: f"${value:,.2f} paid by others",
        "tiny": lambda value: "five tiny claims" if value else "whole set",
    }
    said = [
        words.get(name, str)(value)
        for name, value in arguments.items()
        if value is not None
    ]
    return shorten(", ".join(said), ABOUT_LENGTH)


def readable(value: Any, indent: str = "") -> str:
    """What a tool gave, as lines a person can read."""
    if isinstance(value, dict):
        named = value.items()
    elif isinstance(value, list):
        named = [("-", each) for each in value]
    else:
        return f"{indent}{value}"
    lines = []
    for name, each in named:
        label = name if name == "-" else f"{name.replace('_', ' ')}:"
        if isinstance(each, dict | list) and each:
            lines.append(f"{indent}{label}\n{readable(each, indent + '  ')}")
        else:
            empty = each is None or each in ([], {}, "")
            lines.append(f"{indent}{label} {'none' if empty else each}")
    return "\n".join(lines)


def shown(answer: str) -> tuple[str, list[api.Source]]:
    """A tool's answer as its card shows it, and the files it came from, if any."""
    try:
        value = json.loads(answer)
    except ValueError:
        return shorten(answer, RESULT_LENGTH), []
    sources = value.pop("sources", []) if isinstance(value, dict) else []
    return shorten(readable(value), RESULT_LENGTH), sources


Execute = Callable[[ToolCallRequest], ToolMessage | Command[Any]]


def describe(error: Exception) -> str:
    return f"{type(error).__name__}: {error}"


def with_card(
    app: App, name: str, arguments: dict[str, Any], do: Callable[[], str]
) -> tuple[str, bool]:
    """Do what a tool call asks for, with its card in the sidebar. Return what the model
    is told, and whether it went well. An action is never tried again: the first try
    may have gone through."""
    kind = KINDS.get(name, "context")
    step_id = app.record_step(name, kind, about(arguments), json.dumps(arguments))
    state = "failed"
    try:
        answer = do() if kind == "action" else retried(do)
    except api.Stopped:
        raise
    except api.Refused as refused:
        state, answer = "refused", refused.detail or str(refused)
    except httpx.TransportError as error:
        failed = describe(error)
        answer = (
            UNKNOWN.format(error=failed) if kind == "action" else f"Failed. {failed}"
        )
    # Whatever went wrong with one tool, the model can say so or try another way.
    except Exception as error:
        log.exception(f"{name} failed")
        answer = f"Failed. {describe(error)}"
    else:
        app.end_step(step_id, "done", *shown(answer))
        return answer, True
    app.end_step(step_id, state, shorten(answer, RESULT_LENGTH), [])
    return answer, False


def on_a_card(request: ToolCallRequest, execute: Execute) -> ToolMessage:
    """Run one of the model's tool calls with its card."""
    call, turn = request.tool_call, request.runtime.context
    name, arguments = call["name"], call["args"]
    assert isinstance(turn, TurnContext)  # noqa: S101

    def do() -> str:
        message = execute(request)
        assert isinstance(message, ToolMessage)  # noqa: S101
        if message.status == "error":
            raise api.Refused(message.text)
        return message.text

    answer, well = with_card(turn.app, name, arguments, do)
    status = "success" if well else "error"
    return ToolMessage(answer, name=name, tool_call_id=call["id"], status=status)


def tool_node(tools: list[BaseTool]) -> ToolNode:
    return ToolNode(tools, handle_tool_errors=False, wrap_tool_call=on_a_card)


def every_tool() -> list[BaseTool]:
    """What the Copilot can call, but for the tools that decide a claim."""
    return [*OURS, *copilot_context.lookups()]
