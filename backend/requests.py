"""What the operations share: a connection for each request, and how they refuse."""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, nullcontext
from http import HTTPStatus
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import Connection

from backend import db


def turns_for(connections: int) -> AbstractAsyncContextManager[None]:
    """Let as many requests use the database at once as there are connections."""
    return asyncio.Semaphore(connections)


def new_turns() -> AbstractAsyncContextManager[None]:
    """The turns for the database in use. Only a pool of connections needs them, and on
    Lambda each request opens its own."""
    pooled = db.is_postgres(db.database_url()) and not db.on_lambda()
    return turns_for(db.POOL_SIZE) if pooled else nullcontext()


def turns(request: Request) -> AbstractAsyncContextManager[None]:
    state = request.app.state
    if not hasattr(state, "turns"):
        state.turns = new_turns()
    return state.turns


async def turn(request: Request) -> AsyncIterator[None]:
    """Wait for a turn to use the database, before taking a thread. FastAPI runs
    requests on 40 threads. If requests waited for a connection on those, a busy
    dispatch would fill them, and the requests holding the connections would have no
    thread to finish on."""
    async with turns(request):
        yield


Turn = Annotated[None, Depends(turn)]


def get_db(_: Turn) -> Iterator[Connection]:
    """Yield a connection for one request, committing if it succeeds."""
    with db.session() as database:
        yield database


def get_autocommit_db(_: Turn) -> Iterator[Connection]:
    """Yield a connection in autocommit, for a request that only reads or that
    writes with one statement: on Supabase a transaction's `BEGIN` and `COMMIT` would
    each cost a round trip. The pool puts the connection back as it was."""
    with db.engine().connect() as database:
        yield database.execution_options(isolation_level="AUTOCOMMIT")


Db = Annotated[Connection, Depends(get_db)]
# For operations that only read.
Read = Annotated[Connection, Depends(get_autocommit_db)]
# For operations that write without a transaction: with one statement, or with two
# that needn't be saved together.
Autocommit = Annotated[Connection, Depends(get_autocommit_db)]


async def in_turn[T](request: Request, work: Callable[[Connection], T]) -> T:
    """Do one piece of an async operation's work on the database, in its turn and in a
    transaction, so that it holds neither while it waits for something else."""

    def in_session() -> T:
        with db.session() as database:
            return work(database)

    async with turns(request):
        return await run_in_threadpool(in_session)


def not_found(what: str) -> HTTPException:
    return HTTPException(HTTPStatus.NOT_FOUND, f"{what} not found")


def gone(message: str) -> HTTPException:
    """For a round that has ended: its work stops here, and isn't tried again."""
    return HTTPException(HTTPStatus.GONE, message)


def conflict(message: str) -> HTTPException:
    return HTTPException(HTTPStatus.CONFLICT, message)
