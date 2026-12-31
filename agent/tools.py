"""The claim agent's tools. Each calls the operation it is named after, through the
Gateway or directly, and fills in what the agent already knows about its claim."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal, Protocol

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from agent import api, memory

DOCUMENT_TITLES = {
    "policy_wording": "Policy wording",
    "claims_manual": "Claims manual",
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
    # The model works a copy as it would the claim, so it isn't told which it has. What
    # a handler sent back reaches it once, as a message that says how to treat it, and
    # only a handler amends a payout.
    hidden = {"evaluation_id", "sent_back", "amendment", "to_amend"}
    return json.dumps({name: claim[name] for name in claim if name not in hidden})


def answer(route: Route, operation: str, **arguments: Any) -> str:
    """What an operation answers, as the model reads it."""
    return json.dumps(route.call(operation, arguments))


def record_tools(route: Route, version: int) -> list[BaseTool]:
    """The tools that work on the claim's own records, through the app. A decision says
    which version of the agent made it."""
    ask = partial(answer, route)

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
        section: str,
        runtime: ToolRuntime[ClaimContext],
    ) -> str:
        """Record the decision on your claim. The payout is 0 unless you approve."""
        return ask(
            "record_decision",
            claim_id=runtime.context.claim_id,
            decision=decision,
            payout=payout,
            reason=reason,
            section=section,
            decided_by=f"UnderCover Agent, version {version}",
        )

    return [
        get_claim,
        get_policy,
        get_claim_history,
        calculate_payout,
        record_decision,
    ]


def count(things: list[Any], name: str) -> str:
    return f"{len(things)} {name}" if len(things) == 1 else f"{len(things)} {name}s"


def term_found(found: dict[str, Any], term: str) -> str:
    return f"Term: {found.get('term', f'{term}, which has no definition')}"


def context_tools(route: Route) -> list[BaseTool]:
    """The tools that look things up in the context layer. Each gives the answer, and as
    its artifact the step that says what was looked up and where that came from."""

    def look_up(
        said: Callable[[dict[str, Any]], str], operation: str, **arguments: Any
    ) -> tuple[str, api.Step]:
        found = route.call(operation, arguments)
        looked_up: api.Step = {
            "kind": "lookup",
            "content": said(found),
            "sources": found["sources"],
        }
        return json.dumps(found), looked_up

    @tool(response_format="content_and_artifact")
    def lookup_term(term: str) -> tuple[str, api.Step]:
        """Look up a term the policy wording defines, such as "unattended"."""
        return look_up(partial(term_found, term=term), "lookup_term", term=term)

    @tool(response_format="content_and_artifact")
    def describe_fields(
        record: Literal["claim", "policy", "previous_claim"],
    ) -> tuple[str, api.Step]:
        """Get what each field means in a claim, a policy or a previous claim."""
        name = record.replace("_", " ")
        return look_up(
            lambda _: f"The fields of a {name}", "describe_fields", record=record
        )

    @tool(response_format="content_and_artifact")
    def get_plan(plan: Literal["economy", "premium", "first"]) -> tuple[str, api.Step]:
        """Get a plan's limits, waiting periods and deductible, and the add-ons."""
        return look_up(lambda found: f"Plan: {found['name']}", "get_plan", plan=plan)

    @tool(response_format="content_and_artifact")
    def get_claim_rules() -> tuple[str, api.Step]:
        """Get the rules for every claim: the filing window, the pre-existing condition
        look-back, repeat claims and meals without receipts."""
        return look_up(lambda _: "The claim rules", "get_claim_rules")

    @tool(response_format="content_and_artifact")
    def search_reference_data(query: str) -> tuple[str, api.Step]:
        """Find facts from outside, such as storms, strikes, places and product prices,
        that contain every word given."""
        return look_up(
            lambda found: f'Search for "{query}": {count(found["facts"], "fact")}',
            "search_reference_data",
            query=query,
        )

    @tool(response_format="content_and_artifact")
    def search_documents(query: str) -> tuple[str, api.Step]:
        """Find the sections of the wording and the manual with every word given, and
        the paragraphs that match. One or two words find the most."""
        return look_up(
            lambda found: (
                f'Search for "{query}": {count(found["sections"], "section")}'
            ),
            "search_documents",
            query=query,
        )

    @tool(response_format="content_and_artifact")
    def read_section(
        document: Literal["policy_wording", "claims_manual"], number: int
    ) -> tuple[str, api.Step]:
        """Read one section of the wording or the manual by its number."""
        return look_up(
            lambda found: f"{DOCUMENT_TITLES[document]}: {found['title']}",
            "read_section",
            document=document,
            number=number,
        )

    return [
        lookup_term,
        describe_fields,
        get_plan,
        get_claim_rules,
        search_reference_data,
        search_documents,
        read_section,
    ]


@tool(memory.TOOL, response_format="content_and_artifact")
def search_memory(
    query: str, runtime: ToolRuntime[ClaimContext]
) -> tuple[str, api.Step]:
    """Search what we remember about this claim's customer from their earlier claims."""
    claim = runtime.context
    if runtime.store is None:
        raise api.Refused("There is no memory to search")
    found = memory.search(runtime.store, claim.customer_id, claim.claim_id, query)
    memories = "\n".join(found) or "Nothing found"
    searched: api.Step = {
        "kind": "memory_search",
        "content": f'Search for "{query}": {memories}',
        "sources": [],
    }
    return json.dumps(found), searched


def claim_tools(route: Route, version: int, *, remembers: bool) -> list[BaseTool]:
    """A version's tools on one route. They are the same on each."""
    ours = [*record_tools(route, version), *context_tools(route)]
    return [*ours, search_memory] if remembers else ours
