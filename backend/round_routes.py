"""The operations for the improver's rounds: those a handler uses, and those the agent
records a round's work with."""

from http import HTTPStatus
from typing import Annotated, Any

from fastapi import APIRouter, Body, Request

from backend import rounds, starting
from backend.auth import AGENT, HANDLER, Senior
from backend.models import (
    ChangeIn,
    EvaluationPlan,
    FinishRoundIn,
    ImproverCallIn,
    Left,
    ProposalDecisionIn,
    ProposalId,
    RecipeIn,
    RejectIn,
    Review,
    Round,
    RoundDetail,
    RoundWork,
    Verdict,
)
from backend.records import Known
from backend.requests import Autocommit, Db, Read, not_found

router = APIRouter(prefix="/api")


@router.get("/rounds", operation_id="list_rounds", dependencies=HANDLER)
def list_rounds(database: Read, known: Known) -> list[Round]:
    """List the improver's rounds, newest first, with where an open one has got to."""
    return rounds.read(database, known)


@router.get("/rounds/{round_id}", operation_id="get_round", dependencies=HANDLER)
def get_round(round_id: int, database: Read, known: Known) -> RoundDetail:
    """Get one round with its proposals, each beside what it would change."""
    found = rounds.detail(database, known, round_id)
    if found is None:
        raise not_found(f"Round {round_id}")
    return found


@router.post("/rounds", operation_id="start_round", status_code=HTTPStatus.ACCEPTED)
async def start_round(handler: Senior, request: Request) -> None:
    """Start a round of improvement, which the agent then works."""
    await starting.start_round(request, handler.handler_id)


@router.post("/rounds/{round_id}/stop", operation_id="stop_round")
def stop_round(round_id: int, handler: Senior, database: Db) -> None:
    """Stop an open round. The agent finds out when it is next refused."""
    rounds.stop(database, round_id, handler.name)


@router.post(
    "/proposals/{proposal_id}/approve",
    operation_id="approve_proposal",
    status_code=HTTPStatus.ACCEPTED,
)
async def approve_proposal(
    proposal_id: int, handler: Senior, known: Known, request: Request
) -> None:
    """Approve the improver's proposal, so that it carries on with it."""
    review = ProposalDecisionIn(
        decision="approved", reason=None, handler_id=handler.handler_id
    )
    await starting.review(request, known, proposal_id, review)


@router.post(
    "/proposals/{proposal_id}/reject",
    operation_id="reject_proposal",
    status_code=HTTPStatus.ACCEPTED,
)
async def reject_proposal(
    proposal_id: int, body: RejectIn, handler: Senior, known: Known, request: Request
) -> None:
    """Reject the improver's proposal, with the reason it is told."""
    review = ProposalDecisionIn(
        decision="rejected", reason=body.reason, handler_id=handler.handler_id
    )
    await starting.review(request, known, proposal_id, review)


@router.get(
    "/runs/rounds/{round_id}", operation_id="get_round_work", dependencies=AGENT
)
def get_round_work(round_id: int, database: Read, known: Known) -> RoundWork:
    """Get an open round for the agent to work."""
    return rounds.to_work(database, known, round_id)


@router.get(
    "/runs/rounds/{round_id}/proposals/{proposal_id}",
    operation_id="get_review",
    dependencies=AGENT,
)
def get_review(round_id: int, proposal_id: int, database: Read) -> Review:
    """Get a handler's review of one of a round's proposals."""
    return rounds.review(database, round_id, proposal_id)


@router.post(
    "/runs/rounds/{round_id}/heard", operation_id="round_heard", dependencies=AGENT
)
def round_heard(round_id: int, database: Autocommit) -> None:
    """Note that the agent is still working on a round and its evaluation."""
    rounds.heard(database, round_id)


@router.post(
    "/runs/rounds/{round_id}/improving",
    operation_id="start_improving",
    dependencies=AGENT,
)
def start_improving(round_id: int, database: Db, known: Known) -> RoundWork:
    """Move a round on from its first evaluations, or stop it without their scores."""
    return rounds.start_improving(database, known, round_id)


@router.get(
    "/runs/rounds/{round_id}/view", operation_id="get_improver_view", dependencies=AGENT
)
def get_improver_view(round_id: int, database: Read, known: Known) -> dict[str, Any]:
    """Get what the improver may read: of the held-out set, only the scores."""
    return rounds.improver_view(database, known, round_id)


@router.post(
    "/runs/rounds/{round_id}/calls",
    operation_id="record_improver_call",
    dependencies=AGENT,
)
def record_improver_call(round_id: int, body: ImproverCallIn, database: Db) -> Left:
    """Record what a call the improver made cost, and say what is left to spend."""
    return Left(left=rounds.record_call(database, round_id, body.model_dump()))


@router.post(
    "/runs/rounds/{round_id}/proposals",
    operation_id="record_proposal",
    dependencies=AGENT,
)
def record_proposal(
    round_id: int,
    body: Annotated[ChangeIn | RecipeIn, Body(discriminator="kind")],
    database: Db,
    known: Known,
) -> ProposalId:
    """Record a proposal, which the round then waits on."""
    return ProposalId(proposal_id=rounds.propose(database, known, round_id, body))


@router.post(
    "/runs/rounds/{round_id}/evaluations",
    operation_id="check_evaluations",
    dependencies=AGENT,
)
def check_evaluations(round_id: int, database: Db, known: Known) -> EvaluationPlan:
    """Say which evaluations the new version needs, if the round can pay for them."""
    return rounds.plan_evaluations(database, known, round_id)


@router.post(
    "/runs/rounds/{round_id}/settle", operation_id="settle_round", dependencies=AGENT
)
def settle_round(round_id: int, database: Db) -> Verdict:
    """Keep the version a round evaluated, or roll it back, by our rule."""
    return rounds.settle(database, round_id)


@router.post(
    "/runs/rounds/{round_id}/finish", operation_id="finish_round", dependencies=AGENT
)
def finish_round(round_id: int, body: FinishRoundIn, database: Db) -> None:
    """End a round the improver has finished with, or that failed."""
    rounds.finish(database, round_id, body.stage, body.note)
