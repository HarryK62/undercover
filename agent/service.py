"""The agent's service: the backend tells it when a handler has signed off a claim,
and it carries on with the claim. `npm run dev` starts it on port 8002.
"""

import logging
import threading
from functools import cache

from fastapi import BackgroundTasks, FastAPI

from agent import api
from agent.harness import ClaimGraph, checkpointer, claim_graph, continue_claim, model

log = logging.getLogger(__name__)
logging.getLogger("agent").setLevel(logging.INFO)

app = FastAPI(title="UnderCover Agent")

# Claims are carried on one at a time.
working = threading.Lock()


@cache
def graph() -> ClaimGraph:
    """Build the claim graph on first use, so the service can start before the
    backend is up."""
    return claim_graph(model(), checkpointer())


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
