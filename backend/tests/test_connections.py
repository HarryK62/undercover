"""On Supabase every request shares four connections, so requests have to wait for
one, and still finish, however many arrive at once."""

import asyncio

import httpx
import pytest
from sqlalchemy import create_engine

from backend import db, main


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
    main.app.state.turns = main.turns_for(db.POOL_SIZE)
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        asked = [client.get("/api/claims/CLM-1001") for _ in range(count)]
        return await asyncio.gather(*asked)


# FastAPI runs requests on 40 threads, so this is more than it has.
def test_many_more_requests_than_connections_all_finish(four_connections):
    replies = asyncio.run(ask_at_once(120))
    assert {reply.status_code for reply in replies} == {200}
