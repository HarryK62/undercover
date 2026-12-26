"""The agent's service: the backend tells it when a handler has signed off a claim,
and it carries on with the claim. `npm run dev` starts it on port 8002.
"""

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import cache

from fastapi import BackgroundTasks, FastAPI

from agent import api
from agent.harness import ClaimGraph, checkpointer, claim_graph, continue_claim, model

log = logging.getLogger(__name__)
logging.getLogger("agent").setLevel(logging.INFO)

# Claims are carried on one at a time, and none before the graph is built.
working = threading.Lock()


@cache
def graph() -> ClaimGraph:
    """Build the claim graph once. A build that fails is tried again next time."""
    return claim_graph(model(), checkpointer())


def warm_up() -> None:
    """Build the graph, opening the checkpointer's pool, so the first sign-off
    doesn't wait for it."""
    with working:
        try:
            graph()
        # Whatever stops it, such as Supabase being down, the first resume builds
        # the graph again and fails that claim's attempt if it still can't.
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
    """Carry on with a claim if it is still in progress."""
    with working:
        claim = api.get_claim(claim_id)
        if claim["status"] != "in_progress":
            status = claim["status"]
            log.info(f"{claim_id} is {status}, so there is nothing to carry on with")
            return
        continue_claim(claim, graph())


@app.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent's service is running."""
    return {"status": "ok"}


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, tasks: BackgroundTasks) -> dict[str, str]:
    """Carry on with a claim in the background, such as one a handler signed off."""
    tasks.add_task(carry_on_with, claim_id)
    return {"claim_id": claim_id}
