"""The agent's service, on port 8002. The backend asks it to start a dispatch or an
evaluation, one at a time, and to carry on with a claim a handler has signed off.
"""

import logging
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import cache
from http import HTTPStatus
from typing import Any, Literal

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import api
from agent.dispatcher import dispatch
from agent.harness import (
    ClaimGraph,
    Saver,
    claim_graphs,
    continue_claim,
    model,
    savers,
)

log = logging.getLogger(__name__)
logging.getLogger("agent").setLevel(logging.INFO)

building = threading.Lock()
# One dispatch or evaluation at a time, and none until the last process's runs are
# marked as stopped.
running = threading.Lock()
ready = threading.Event()
# How often to look for the backend, which may start after this service.
LOOK_AGAIN = 1.0


# What compiles the claim graph of each version used since the service started.
built: dict[int, Callable[[], ClaimGraph]] = {}


@cache
def shared_savers() -> Callable[[], Saver]:
    """The checkpointers, built once, so the process has one pool of connections."""
    return savers()


def graphs(version: int | None = None) -> Callable[[], ClaimGraph]:
    """Return what compiles a version's graph for each claim run, built once. A build
    that fails is tried again next time. A claim that a handler signed off has only
    its payment left, which is the same in every version, so it asks for none."""
    with building:
        if version is None and built:
            return next(iter(built.values()))
        if version in built:
            return built[version]
        used = (
            api.get_configuration(version)
            if version
            else api.get_current_configuration()
        )
        made = claim_graphs(model(used), used["instructions"], shared_savers())
        built[used["version"]] = made
        return made


def get_ready() -> None:
    """Mark any run a stopped process left running as stopped, once the backend is
    up. Then build the claim graph, opening the checkpointer's pool, so the first
    claim doesn't wait for it."""
    while True:
        try:
            api.stop_open_runs()
            break
        except (httpx.TransportError, api.Refused):
            time.sleep(LOOK_AGAIN)
    ready.set()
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
    threading.Thread(target=get_ready, daemon=True).start()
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


class DispatchIn(BaseModel):
    agents: int = Field(ge=1, le=25)


class EvaluationIn(DispatchIn):
    claim_set: Literal["evaluation", "held_out"]
    tiny: bool


def create_run(body: DispatchIn | EvaluationIn) -> dict[str, Any]:
    if isinstance(body, EvaluationIn):
        return api.create_run("evaluation", body.claim_set, body.tiny, body.agents)
    return api.create_run("dispatch", None, False, body.agents)


def work_run(body: DispatchIn | EvaluationIn) -> None:
    """Create a run and work its claims, then say whether it finished. The caller
    holds `running`, which this lets go of."""
    try:
        # A run whose end couldn't be recorded, as the backend was down.
        api.stop_open_runs()
        run = create_run(body)
        run_id = run["run_id"]
        try:
            finished = dispatch(graphs(run["version"]), body.agents, run_id, [])
        except Exception:
            log.exception(f"Run {run_id} failed")
            finished = False
        api.finish_run(run_id, "finished" if finished else "stopped")
    except (httpx.HTTPError, api.Refused):
        log.exception("The run couldn't be recorded")
    finally:
        running.release()


def start_run(body: DispatchIn | EvaluationIn) -> None:
    """Start a run in the background, or refuse while another is going."""
    if not ready.is_set():
        raise HTTPException(
            HTTPStatus.CONFLICT,
            "The agent's service is still starting. Try again in a moment.",
        )
    if not running.acquire(blocking=False):
        raise HTTPException(
            HTTPStatus.CONFLICT,
            "A dispatch or an evaluation is already running. "
            "Start another when it has finished.",
        )
    threading.Thread(target=work_run, args=(body,), daemon=True).start()


@app.post("/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(body: DispatchIn) -> DispatchIn:
    """Start working the queue in the background, with up to N claim agents."""
    start_run(body)
    return body


@app.post("/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(body: EvaluationIn) -> EvaluationIn:
    """Start working copies of a labelled set, with up to N claim agents."""
    start_run(body)
    return body
