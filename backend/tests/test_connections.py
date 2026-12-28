"""On Supabase every request shares four connections, so requests have to wait for
one, and still finish, however many arrive at once."""

import asyncio

import httpx
import pytest
from sqlalchemy import create_engine, text

from backend import db, main, requests
from backend.tests.tokens import AGENT


@pytest.fixture
def four_connections(client, monkeypatch):
    """SQLite with a pool like Supabase's, which gives up sooner."""
    engine = create_engine(
        db.database_url(), pool_size=db.POOL_SIZE, max_overflow=0, pool_timeout=2
    )
    monkeypatch.setattr(db, "engine", lambda: engine)
    yield
    engine.dispose()


async def ask_at_once(count):
    main.app.state.turns = requests.turns_for(db.POOL_SIZE)
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", headers=AGENT
    ) as client:
        asked = [client.get("/api/claims/CLM-1001") for _ in range(count)]
        return await asyncio.gather(*asked)


# FastAPI runs requests on 40 threads, so this is more than it has.
def test_many_more_requests_than_connections_all_finish(four_connections):
    replies = asyncio.run(ask_at_once(120))
    assert {reply.status_code for reply in replies} == {200}


@pytest.fixture
def pool_of_one(tmp_path, monkeypatch):
    """A pool of one connection, with a clock the test moves and the pings it sent."""
    clock = [1000.0]
    monkeypatch.setattr(db.time, "monotonic", lambda: clock[0])
    engine = create_engine(
        f"sqlite:///{tmp_path / 'pool.db'}", pool_size=1, max_overflow=0
    )
    db.ping_idle_connections(engine)
    pinged = []
    real_ping = engine.dialect.do_ping

    def ping(connection):
        pinged.append(connection)
        return real_ping(connection)

    monkeypatch.setattr(engine.dialect, "do_ping", ping)
    yield engine, clock, pinged
    engine.dispose()


def ask(engine):
    with engine.connect() as connection:
        assert connection.execute(text("SELECT 1")).scalar() == 1
        return connection.connection.dbapi_connection


def test_only_a_connection_idle_for_a_while_is_pinged(pool_of_one):
    engine, clock, pinged = pool_of_one
    first = ask(engine)
    clock[0] += db.PING_AFTER - 1
    assert ask(engine) is first
    assert pinged == []
    # Its last use counts, not when it was opened.
    clock[0] += db.PING_AFTER - 1
    ask(engine)
    assert pinged == []
    clock[0] += db.PING_AFTER
    assert ask(engine) is first
    assert pinged == [first]


def test_a_dead_idle_connection_is_replaced(pool_of_one):
    engine, clock, pinged = pool_of_one
    first = ask(engine)
    first.close()
    clock[0] += db.PING_AFTER
    assert ask(engine) is not first
    assert pinged == [first]
