"""The claim agent's tools. Each calls the backend operation it is named after."""

import json
from dataclasses import dataclass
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
    """The claim a claim agent is working on, and the run it's part of, if any."""

    claim_id: str
    run_id: int | None


def claim_text(claim_id: str) -> str:
    """A claim as the claim agent reads it, which is also what the check reads."""
    claim = api.get_claim(claim_id)
    # The model works a copy as it would the claim, so it isn't told which it has.
    del claim["evaluation_id"]
    return json.dumps(claim)


@tool
def get_claim(runtime: ToolRuntime[ClaimContext]) -> str:
    """Get your claim in full: story, items, documents and any decision recorded."""
    return claim_text(runtime.context.claim_id)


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
    found = api.read_section(document, section)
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
        api.calculate_payout(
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


CLAIM_TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    get_contents,
    search_documents,
    read_section,
    calculate_payout,
    record_decision,
]
