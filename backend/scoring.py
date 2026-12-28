"""How well the agent did against our handlers, with the measures from our team's
labs (`labs/week2day1.ipynb`)."""

from dataclasses import dataclass
from statistics import fmean

from backend.models import Averages, DecisionKind, Scores

WRONGFUL_DECLINE = 1500
NEEDLESS_REFERRAL = 50
# A payout this close to the handler's is right.
CLOSE = 1
# The judge's two checks are probabilities, shown as yes from here up.
LIKELY = 0.5


@dataclass(frozen=True)
class Answer:
    decision: DecisionKind
    payout: float


@dataclass(frozen=True)
class Scored:
    """A claim the agent worked, with the handler's answer, and what it took."""

    agent: Answer
    handler: Answer
    cost: float
    seconds: float
    model_seconds: float
    grade: float | None = None


def answer(decision: DecisionKind | None, payout: float | None) -> Answer:
    """The agent's answer. A claim it didn't decide counts as a referral."""
    return Answer(decision or "refer", payout or 0)


def difference(agent: Answer, handler: Answer) -> float:
    return round(abs(agent.payout - handler.payout), 2)


def is_right(agent: Answer, handler: Answer) -> bool:
    """Whether the decision is the handler's, and the payout within a dollar."""
    return agent.decision == handler.decision and difference(agent, handler) <= CLOSE


def mistake_cost(agent: Answer, handler: Answer) -> float:
    """What the agent's answer costs UnderCover, against the handler's."""
    if agent.decision == handler.decision:
        return difference(agent, handler)
    if agent.decision == "decline":
        return WRONGFUL_DECLINE
    if agent.decision == "approve":
        return agent.payout
    return NEEDLESS_REFERRAL


def score(claims: list[Scored]) -> Scores:
    """The measures for a whole evaluation."""
    grades = [c.grade for c in claims if c.grade is not None]
    return Scores(
        decision_accuracy=fmean(c.agent.decision == c.handler.decision for c in claims),
        accuracy=fmean(is_right(c.agent, c.handler) for c in claims),
        cost_of_mistakes=sum(mistake_cost(c.agent, c.handler) for c in claims),
        straight_through=fmean(c.agent.decision != "refer" for c in claims),
        grade=fmean(grades) if grades else None,
        graded=len(grades),
        cost_per_claim=fmean(c.cost for c in claims),
        seconds_per_claim=fmean(c.seconds for c in claims),
        model_seconds_per_claim=fmean(c.model_seconds for c in claims),
    )


def average(evaluations: list[Averages]) -> Averages | None:
    """The average of a version's evaluations, or None before there are any."""
    if not evaluations:
        return None

    def mean(name: str) -> float:
        return fmean(getattr(e, name) for e in evaluations)

    names = [name for name in Averages.model_fields if name != "runs"]
    return Averages(runs=len(evaluations), **{name: mean(name) for name in names})
