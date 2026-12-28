"""The agent's service: the backend tells it when a handler has signed off a claim,
and it carries on with the claim. `npm run dev` starts it on port 8002.
"""

import logging
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import cache

from fastapi import BackgroundTasks, FastAPI

from agent.harness import ClaimGraph, claim_graphs, continue_claim, model, savers

log = logging.getLogger(__name__)
logging.getLogger("agent").setLevel(logging.INFO)

building = threading.Lock()


@cache
def build() -> Callable[[], ClaimGraph]:
    return claim_graphs(model(), savers())


def graphs() -> Callable[[], ClaimGraph]:
    """Return what compiles a graph for each claim run, built once, so the process
    has one pool of connections. A build that fails is tried again next time."""
    with building:
        return build()


def warm_up() -> None:
    """Build the graph, opening the checkpointer's pool, so the first sign-off
    doesn't wait for it."""
    try:
        graphs()
    # Whatever stops it, such as Supabase being down, the first claim builds the
    # graph again.
    except Exception:
        log.warning("The claim graph wasn't built at start", exc_info=True)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # In the background, so the service answers at once, even when Supabase or the
    # backend is down.
    threading.Thread(target=warm_up, daemon=True).start()
    yield


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)


def carry_on_with(claim_id: str) -> None:
    """Carry on with a claim a handler has signed off, beside any dispatch."""
    continue_claim(claim_id, graphs()())


@app.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent's service is running."""
    return {"status": "ok"}


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, tasks: BackgroundTasks) -> dict[str, str]:
    """Carry on with a claim in the background, such as one a handler signed off."""
    tasks.add_task(carry_on_with, claim_id)
    return {"claim_id": claim_id}
