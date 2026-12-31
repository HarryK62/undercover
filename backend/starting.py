"""Starting the agent's work, one piece at a time: a dispatch, an evaluation, or a
round of the improver while it works on it. A start is saved first, in a short
transaction, and then the agent is asked, with no connection held. If the agent doesn't
take the work, the start is undone. If we can't know whether it did, the start stands:
the agent speaks of the work, or in five minutes it counts as stopped."""

from collections.abc import Callable
from functools import partial
from typing import Any

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import Connection, select, update

from backend import agent_service, configuration, db, rounds, runs
from backend.models import ProposalDecisionIn, Run, RunIn
from backend.records import Records
from backend.requests import conflict, in_turn

STOPPED_ANSWERING = "The agent stopped answering."


def going(database: Connection) -> str | None:
    """What the agent is working on, if anything. Resumed claims don't count, and a
    round's evaluation is part of its round."""
    r = db.runs.c
    kind = database.execute(
        select(r.kind).where(r.status == "running", r.round_id.is_(None))
    ).scalar()
    if kind:
        return "A dispatch" if kind == "dispatch" else "An evaluation"
    return "The improver's work on a round" if rounds.working(database) else None


def make_room(database: Connection) -> None:
    """Take the lock until this start is saved, stop work the agent no longer speaks
    of, and refuse if any is still going."""
    database.execute(update(db.start_lock).values(taken_at=db.precise_now()))
    runs.stop_quiet(database, STOPPED_ANSWERING)
    rounds.stop_quiet(database, STOPPED_ANSWERING)
    what = going(database)
    if what:
        raise conflict(f"{what} is already running. Try again when it has finished.")


async def start[T](
    request: Request,
    save: Callable[[Connection], T],
    ask: Callable[[T], None],
    undo: Callable[[Connection, T, str], None],
) -> T:
    """Save a start if there is room for it, then ask the agent for the work. Return
    what was saved."""

    def begin(database: Connection) -> T:
        make_room(database)
        return save(database)

    saved = await in_turn(request, begin)
    try:
        await run_in_threadpool(ask, saved)
    except agent_service.NotTaken as refused:
        reason = refused.detail
        await in_turn(request, lambda database: undo(database, saved, reason))
        raise
    return saved


async def start_run(request: Request, **run: Any) -> Run:
    """Start a dispatch of the queue, or an evaluation of a set."""
    body = RunIn(round_id=None, **run)
    return await start(
        request,
        lambda database: runs.create(database, body, configuration.current(database)),
        lambda made: agent_service.start("work_run", run_id=made.run_id),
        lambda database, made, reason: runs.stop(database, made.run_id, reason),
    )


async def start_round(request: Request, handler_id: str) -> None:
    await start(
        request,
        partial(rounds.create, handler_id=handler_id),
        lambda round_id: agent_service.start("work_round", round_id=round_id),
        rounds.cancel,
    )


async def review(
    request: Request, known: Records, proposal_id: int, body: ProposalDecisionIn
) -> None:
    """Record a handler's review of a proposal, so that the improver carries on."""
    await start(
        request,
        lambda database: rounds.decide(database, known, proposal_id, body),
        lambda reviewed: agent_service.start(
            "carry_round_on",
            round_id=reviewed.round_id,
            proposal_id=reviewed.proposal_id,
        ),
        lambda database, reviewed, _: rounds.clear_review(database, reviewed),
    )
