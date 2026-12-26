"""The agents' tools. Each calls the backend operation it is named after, except
work_claim, which hands a claim to a claim agent.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field

from agent import api

DOCUMENT_TITLES: dict[api.DocumentName, str] = {
    "wording": "Policy wording",
    "manual": "Claims manual",
}


Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str = Field(description="What the item or expense is")
    amount: float = Field(
        description="The total claimed for the line in US dollars, before any "
        "limits. For several items, the total for all of them"
    )
    quantity: int = Field(
        ge=1,
        description="How many separate items the line holds, such as 3 for three "
        "shirts. A pair or a set is one item. 1 for anything else",
    )
    kind: Literal[
        "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
    ] = Field(
        description=(
            "item: a belonging, or a pair or set that counts as one item. "
            "electronics: only a phone, tablet, laptop, camera or its lens, "
            "e-reader or smartwatch; any other device is an item. "
            "cash: cash that was lost or stolen. "
            "expense: any other cost with a receipt, such as a medical bill, a "
            "meal, a taxi, a fee or a prepaid trip cost. "
            "hotel: a hotel during a trip delay. "
            "meals_without_receipts: meals during a trip delay with no receipts."
        )
    )
    nights: int = Field(description="For a hotel, the number of nights; otherwise 0")
    hours: float = Field(
        description="For meals without receipts, the length of the delay in hours; "
        "otherwise 0"
    )


@dataclass
class ClaimContext:
    """The claim a claim agent is working on."""

    claim_id: str


@dataclass
class RunContext:
    """A run of the queue: its cap (0 for none), how to work a claim, and the claims
    it has taken on."""

    run_id: int
    cap: int
    work_claim: Callable[[str], str]
    worked: set[str] = field(default_factory=set)

    def room(self) -> int | None:
        """Return how many more claims the run may take on, or None with no cap."""
        return None if self.cap == 0 else self.cap - len(self.worked)


@tool
def get_claim(runtime: ToolRuntime[ClaimContext]) -> str:
    """Get your claim in full: story, items, documents and any decision recorded."""
    return json.dumps(api.get_claim(runtime.context.claim_id))


@tool
def get_policy(policy_id: str) -> str:
    """Get a policy: its plan and limits, add-ons, dates, trip cost and travelers."""
    return json.dumps(api.get_policy(policy_id))


@tool
def get_claim_history(customer_id: str) -> str:
    """Get the customer's earlier claims."""
    return json.dumps(api.get_claim_history(customer_id))


@tool
def get_contents() -> str:
    """List the numbered sections of the policy wording and the claims manual."""
    return json.dumps(api.get_contents())


@tool
def search_documents(query: str) -> str:
    """Find the sections of the wording and the manual containing a word or phrase,
    with the paragraphs that contain it."""
    return json.dumps(api.search_documents(query))


@tool(response_format="content_and_artifact")
def read_section(
    document: api.DocumentName, section: str
) -> tuple[str, tuple[api.StepKind, str]]:
    """Read one section of the wording or the manual by number, as ("manual", "9")."""
    found = api.get_section(document, section)
    read = f"{DOCUMENT_TITLES[document]}: {found['title']}"
    return f"{read}\n\n{found['text']}", ("read", read)


@tool(parse_docstring=True)
def calculate_payout(
    benefit: Benefit,
    lines: list[Line],
    paid_by_others: float,
    runtime: ToolRuntime[ClaimContext],
) -> str:
    """Work out the payout on an approved claim with UnderCover's payout rules.

    Args:
        benefit: The benefit the claim is paid under
        lines: The covered items and expenses, one for each line of the claim,
            with any excluded ones left out. A pair or a set counts as one item
        paid_by_others: Anything a carrier, hotel or other party has paid or
            refunded for the same loss, or 0

    Returns:
        The calculation, the payout and whether it needs a handler's sign-off
    """
    return json.dumps(
        api.work_out_payout(
            runtime.context.claim_id,
            benefit,
            [line.model_dump() for line in lines],
            paid_by_others,
        )
    )


@tool
def record_decision(
    decision: api.DecisionKind,
    payout: float,
    reason: str,
    policy_section: str,
    runtime: ToolRuntime[ClaimContext],
) -> str:
    """Record the decision on your claim. The payout is 0 unless you approve."""
    claim_id = runtime.context.claim_id
    return json.dumps(
        api.record_decision(claim_id, decision, payout, reason, policy_section)
    )


@tool
def pay_claim(amount: float, runtime: ToolRuntime[ClaimContext]) -> str:
    """Pay your approved claim exactly the payout that was approved."""
    return json.dumps(api.pay_claim(runtime.context.claim_id, amount))


@tool
def list_waiting_claims(runtime: ToolRuntime[RunContext]) -> str:
    """List the waiting claims, oldest first, and how many this run may work."""
    run = runtime.context
    claims = sorted(api.list_claims(), key=lambda claim: claim["submitted_on"])
    lines = [
        f"{c['claim_id']} | {c['claim_type']} | ${c['amount_claimed']:,.2f} | "
        f"submitted {c['submitted_on']} | {c['summary']}"
        + (" | failed once, back in the queue" if c["claim_id"] in run.worked else "")
        for c in claims
        if c["status"] == "waiting"
    ]
    if not lines:
        return "No claims are waiting."
    room = run.room()
    left = (
        "This run has no cap."
        if room is None
        else f"You may work {room} more claims in this run."
    )
    return "\n".join([*lines, left])


@tool
def write_todos(todos: list[api.Todo], runtime: ToolRuntime[RunContext]) -> str:
    """Replace the run's to-do list, which the team watches, with the whole list."""
    api.update_todos(runtime.context.run_id, todos)
    return f"The to-do list has {len(todos)} items."


@tool
def work_claim(claim_id: str, runtime: ToolRuntime[RunContext]) -> str:
    """Hand one claim to a claim agent, and get its outcome back in one line."""
    run = runtime.context
    if claim_id not in run.worked:
        if run.room() == 0:
            return (
                f"The cap of {run.cap} claims for this run is reached. "
                f"Leave {claim_id} waiting."
            )
        run.worked.add(claim_id)
    return run.work_claim(claim_id)


CLAIM_TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    get_contents,
    search_documents,
    read_section,
    calculate_payout,
    record_decision,
    pay_claim,
]
QUEUE_TOOLS = [list_waiting_claims, write_todos, work_claim]
