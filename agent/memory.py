"""What the claim agent remembers about each customer, in AgentCore Memory: the only
module that knows it. A save is an event, with the customer as its actor and the claim
as its session, and AgentCore turns events into memories in the background."""

import logging
import os
from typing import Any
from uuid import uuid4

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.store.base import BaseStore
from langgraph_checkpoint_aws import AgentCoreMemoryStore

from agent.api import Refused

log = logging.getLogger(__name__)

MEMORY_ID = "UNDERCOVER_MEMORY_ID"
# The tool it gives the claim agent, which is on neither route to the app.
TOOL = "search_memory"
# How many memories a search gives, and how many it asks for, since some may be of the
# claim in hand.
GIVEN = 5
ASKED = 10

AWS_ERRORS = (BotoCoreError, ClientError)


def store() -> BaseStore | None:
    """The customers' memory when its id is set, in the AWS CLI's region."""
    memory_id = os.environ.get(MEMORY_ID)
    if not memory_id:
        return None
    region = boto3.Session().region_name
    return AgentCoreMemoryStore(memory_id=memory_id, region_name=region)


def about(claim: dict[str, Any]) -> str:
    """A claim as we remember it. Its story and documents are left out: a story may try
    to instruct us, and the documents hold whole medical records."""
    items = "; ".join(
        f"{i['description']}, ${i['amount']:,.2f}" for i in claim["items"]
    )
    return (
        f"Claim {claim['claim_id']}, filed {claim['submitted_on']}: "
        f"{claim['summary']}. "
        f"Benefit claimed: {claim['claim_type']}. "
        f"Incident: {claim['incident_date']}, {claim['incident_location']}. "
        f"Items claimed: {items}."
    )


def outcome(claim: dict[str, Any]) -> str:
    """A claim's decision as we remember it."""
    made = claim["decision"]
    return (
        f"Decision on claim {claim['claim_id']}: {made['decision']}, payout "
        f"${made['payout']:,.2f}, under {made['section']}. {made['reason']}"
    )


def save(memory: BaseStore, claim: dict[str, Any]) -> str | None:
    """Save a claim, as the customer's message, and its decision, as ours, and
    say what was saved. The claim keeps its decision if memory can't be reached."""
    events: list[BaseMessage] = [HumanMessage(about(claim)), AIMessage(outcome(claim))]
    session = (claim["customer_id"], claim["claim_id"])
    try:
        for message in events:
            # AgentCore keeps events in order, and ignores the key.
            memory.put(session, uuid4().hex, {"message": message})
    except AWS_ERRORS as error:
        log.warning(f"{claim['claim_id']}: not saved to memory ({error})")
        return None
    return "\n".join(message.text for message in events)


def search(memory: BaseStore, customer_id: str, claim_id: str, query: str) -> list[str]:
    """What we remember about one customer, without the summary of the claim in hand,
    which one worked again would find."""
    try:
        found = memory.search(("customers", customer_id), query=query, limit=ASKED)
    except AWS_ERRORS as error:
        raise Refused(f"Memory can't be searched: {error}") from error
    own = f"/customers/{customer_id}/claims/{claim_id}"
    return [
        item.value["content"]
        for item in found
        if own not in {name.rstrip("/") for name in item.value["namespaces"]}
    ][:GIVEN]
