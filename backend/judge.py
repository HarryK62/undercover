"""The judge: Jev, a decision model that grades each of the agent's explanations against
the handler's reason, as in our team's lab (`labs/week2day5.ipynb`). OpenRouter's
Decisions endpoint is in alpha, and this is the only place that calls it."""

import asyncio
import logging
import os
from dataclasses import dataclass
from typing import Any

import httpx
from openrouter import OpenRouter
from openrouter.components import (
    DecisionsNoulAnswer,
    DecisionsResponse,
    DecisionsScoreAnswer,
)
from openrouter.errors import OpenRouterError

from backend.configuration import model_from_environment
from backend.models import Grade, Letter

logger = logging.getLogger(__name__)

JEV = "typesafe/jev-1.13"
# The timeout covers each stage of a call, so the deadline covers them all together.
CALL_TIMEOUT_MS = 10_000
DEADLINE = 12.0

# Jev numbers the grades by their position in the list, so F is 0 and A is 3.
RUBRIC: dict[Letter, str] = {
    "F": "different grounds from the handler's reason, or it contradicts the "
    "handler's reason",
    "C": "partly the same as the handler's reason: one of the handler's grounds or "
    "the section is missing, or it adds a ground the handler did not give",
    "B": "the same grounds and the same section of the policy wording as the "
    "handler's reason",
    "A": "the same grounds and section as the handler's reason, and clearly better "
    "expressed: clearer for the customer, with the section and the figures, shorter, "
    "and no jargon",
}
GRADES = list(RUBRIC)

QUESTIONS: dict[str, Any] = {
    "grade": {
        "type": "score",
        "instructions": "An expert claims handler decided a travel insurance claim and "
        "gave `handler.reason`, resting on `handler.reference`. Grade how well "
        "`agent.rationale` explains the same decision.",
        "criteria": [f"{letter}: {text}" for letter, text in RUBRIC.items()],
    },
    "same_grounds": {
        "type": "noul",
        "instructions": "`agent.rationale` gives the same main grounds for the "
        "decision as `handler.reason`",
    },
    "same_section": {
        "type": "noul",
        "instructions": "`agent.rationale` refers to the same section of the policy "
        "wording as `handler.reference`",
    },
}

UNDECIDED = Grade(score=0, letter="F", same_grounds=0, same_section=0)


@dataclass(frozen=True)
class Explanation:
    """The agent's decision on a claim beside the handler's. The agent's is None if it
    didn't decide."""

    claim_id: str
    decision: str | None
    reason: str | None
    section: str | None
    handler_decision: str
    handler_reason: str
    reference: str


@dataclass
class Graded:
    """The grades by claim, without those the judge couldn't grade, and its cost."""

    grades: dict[str, Grade]
    cost: float = 0


def state_of(claim: Explanation) -> dict[str, Any]:
    return {
        "handler": {
            "decision": claim.handler_decision,
            "reason": claim.handler_reason,
            "reference": claim.reference,
        },
        "agent": {
            "decision": claim.decision,
            "rationale": f"{claim.reason} (Policy wording, section {claim.section})",
        },
    }


def grade_of(response: DecisionsResponse) -> Grade | None:
    """The judge's answers as a grade, or None if one is missing. The letter is the
    most likely level, which can differ from the score rounded."""
    grade = response.answers.get("grade")
    grounds = response.answers.get("same_grounds")
    section = response.answers.get("same_section")
    if (
        not isinstance(grade, DecisionsScoreAnswer)
        or not grade.probabilities
        or not isinstance(grounds, DecisionsNoulAnswer)
        or not isinstance(section, DecisionsNoulAnswer)
    ):
        return None
    most_likely = max(grade.probabilities, key=grade.probabilities.__getitem__)
    return Grade(
        score=grade.score,
        letter=GRADES[int(most_likely)],
        same_grounds=grounds.noul,
        same_section=section.noul,
    )


async def grade(claims: list[Explanation]) -> Graded:
    """Grade claims in parallel, before the deadline. A claim the agent didn't decide
    is an F, without asking. The judge is off with a free model."""
    if model_from_environment():
        return Graded({})
    graded = Graded({c.claim_id: UNDECIDED for c in claims if c.decision is None})
    decided = [c for c in claims if c.decision is not None]
    # The client ignores an address of its own, so each call is given it.
    origin = os.environ.get("OPENROUTER_ORIGIN", "https://openrouter.ai")

    async with OpenRouter(api_key=os.environ.get("OPENROUTER_API_KEY")) as client:

        async def ask(claim: Explanation) -> None:
            try:
                response = await client.alpha.decisions.create_async(
                    model=JEV,
                    state=state_of(claim),
                    questions=QUESTIONS,
                    server_url=origin,
                    timeout_ms=CALL_TIMEOUT_MS,
                    retries=None,
                )
            except (OpenRouterError, httpx.HTTPError) as error:
                logger.warning("%s not graded: %r", claim.claim_id, error)
                return
            graded.cost += response.usage.cost or 0
            found = grade_of(response)
            if found:
                graded.grades[claim.claim_id] = found

        try:
            async with asyncio.timeout(DEADLINE):
                await asyncio.gather(*(ask(claim) for claim in decided))
        except TimeoutError:
            logger.warning("The judge took too long, so some claims aren't graded")
    return graded
