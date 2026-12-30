"""The claim agent's tools. Each calls the operation it is named after, through the
Gateway or directly, and fills in what the agent already knows about its claim."""

import json
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool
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
    """The claim a claim agent is working on, whose it is, and the run it's part of, if
    any."""

    claim_id: str
    policy_id: str
    customer_id: str
    run_id: int | None


class Route(Protocol):
    """A way to the operations behind the agent's tools: `direct` or `gateway`."""

    def call(self, operation: str, arguments: dict[str, Any]) -> Any: ...

    def shown(self, operation: str) -> str: ...


def claim_text(claim: dict[str, Any]) -> str:
    """A claim as the claim agent reads it, which is also what the check reads."""
    # The model works a copy as it would the claim, so it isn't told which it has.
    del claim["evaluation_id"]
    return json.dumps(claim)


def claim_tools(route: Route) -> list[BaseTool]:
    """The claim agent's tools on one route. They are the same on each."""

    def ask(operation: str, **arguments: Any) -> str:
        return json.dumps(route.call(operation, arguments))

    @tool
    def get_claim(runtime: ToolRuntime[ClaimContext]) -> str:
        """Get your claim in full: story, items, documents and any decision recorded."""
        claim_id = runtime.context.claim_id
        return claim_text(route.call("get_claim", {"claim_id": claim_id}))

    @tool
    def get_policy(runtime: ToolRuntime[ClaimContext]) -> str:
        """Get your claim's policy: its plan and limits, add-ons, dates, trip cost and
        travelers."""
        return ask("get_policy", policy_id=runtime.context.policy_id)

    @tool
    def get_claim_history(runtime: ToolRuntime[ClaimContext]) -> str:
        """Get your claim's customer's earlier claims."""
        return ask("get_claim_history", customer_id=runtime.context.customer_id)

    @tool
    def get_contents() -> str:
        """List the numbered sections of the policy wording and the claims manual."""
        return json.dumps(api.get_contents())

    @tool
    def search_documents(query: str) -> str:
        """Find the sections of the wording and the manual containing a word or phrase,
        with the paragraphs that contain it."""
        return ask("search_documents", query=query)

    @tool(response_format="content_and_artifact")
    def read_section(
        document: api.DocumentName, section: str
    ) -> tuple[str, tuple[api.StepKind, str]]:
        """Read one section of the wording or the manual by number, as
        ("manual", "9")."""
        found = route.call(
            "read_section", {"document_name": document, "number": section}
        )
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
        return ask(
            "calculate_payout",
            claim_id=runtime.context.claim_id,
            benefit=benefit,
            lines=[line.model_dump() for line in lines],
            paid_by_others=paid_by_others,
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
        return ask(
            "record_decision",
            claim_id=runtime.context.claim_id,
            decision=decision,
            payout=payout,
            reason=reason,
            policy_section=policy_section,
        )

    return [
        get_claim,
        get_policy,
        get_claim_history,
        get_contents,
        search_documents,
        read_section,
        calculate_payout,
        record_decision,
    ]
