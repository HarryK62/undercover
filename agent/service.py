"""The agent's service, on port 8002. The backend asks it to start a dispatch, an
evaluation or a round of improvement, one at a time, to carry on with a round once a
handler has decided on its proposal, and with a claim a handler has signed off.
"""

import logging
import os
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from functools import cache, partial
from http import HTTPStatus
from typing import Any, Literal

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import api, improver, improver_api
from agent.dispatcher import dispatch
from agent.harness import (
    CantResume,
    ClaimGraph,
    Saver,
    answered,
    claim_graphs,
    end_claim,
    model,
    savers,
)

log = logging.getLogger(__name__)
logging.getLogger("agent").setLevel(logging.INFO)

building = threading.Lock()
# Set once the last process's runs are marked as stopped.
ready = threading.Event()
# How often to look for the backend, which may start after this service.
LOOK_AGAIN = 1.0
# How often the backend hears that some work is still going. It allows five minutes.
SPEAK_EVERY = 60.0


class OneAtATime:
    """The service's one place for work: a dispatch, an evaluation or a stretch of the
    improver's work on a round."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.doing = ""

    def hold(self, what: str) -> None:
        """Take the place, or refuse, saying what has it."""
        if not ready.is_set():
            raise HTTPException(
                HTTPStatus.CONFLICT,
                "The agent's service is still starting. Try again in a moment.",
            )
        if not self.lock.acquire(blocking=False):
            raise HTTPException(
                HTTPStatus.CONFLICT,
                f"{self.doing} is already running. Try again when it has finished.",
            )
        self.doing = what

    def locked(self) -> bool:
        return self.lock.locked()

    def release(self) -> None:
        self.lock.release()


running = OneAtATime()


# What compiles the claim graph of each version used since the service started, and
# whether it's for evaluations, which have no memory.
built: dict[tuple[int, bool], Callable[[], ClaimGraph]] = {}


@cache
def shared_savers() -> Callable[[], Saver]:
    """The checkpointers, built once, so the process has one pool of connections."""
    return savers()


def new_saver() -> Saver:
    """A checkpointer for the improver. It waits for the graph built as the service
    starts, since two threads can't set up the checkpointer's tables at once."""
    with building:
        return shared_savers()()


def graphs(
    version: int | None = None, evaluation: bool = False
) -> Callable[[], ClaimGraph]:
    """Return what compiles a version's graph for each claim run, or the current
    version's, built once. A build that fails is tried again next time."""
    with building:
        if version is not None and (version, evaluation) in built:
            return built[version, evaluation]
        used = (
            api.get_configuration(version)
            if version
            else api.get_current_configuration()
        )
        if (used["version"], evaluation) in built:
            return built[used["version"], evaluation]
        made = claim_graphs(
            model(used),
            model(api.get_check_setup()),
            used,
            shared_savers(),
            evaluation=evaluation,
        )
        built[used["version"], evaluation] = made
        return made


def get_ready() -> None:
    """Mark any run a stopped process left running as stopped, once the backend is
    up. Then build the claim graph, opening the checkpointer's pool, so the first
    claim doesn't wait for it."""
    warned = False
    while True:
        try:
            api.stop_open_runs()
            break
        except httpx.TransportError:
            pass
        except api.Refused as refused:
            if refused.status == HTTPStatus.UNAUTHORIZED and not warned:
                warned = True
                log.warning(f"The backend refused {api.KEY}: is it the same there?")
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
    if not os.environ.get(api.KEY):
        raise RuntimeError(
            f"{api.KEY} is missing. Add it to .env, as the backend refuses the agent "
            "without it."
        )
    # In the background, so the service answers at once, even when Supabase or the
    # backend is down.
    threading.Thread(target=get_ready, daemon=True).start()
    yield


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)


@contextmanager
def heard(tell: Callable[[], None]) -> Iterator[None]:
    """Tell the backend every minute that some work is still going."""
    done = threading.Event()

    def speak() -> None:
        while not done.wait(SPEAK_EVERY):
            try:
                tell()
            except (httpx.HTTPError, api.Refused) as error:
                log.warning(f"The backend wasn't told of work going on: {error}")

    threading.Thread(target=speak, daemon=True).start()
    try:
        yield
    finally:
        done.set()


def carry_on_with(claim: dict[str, Any], new_graph: Callable[[], ClaimGraph]) -> None:
    """End a claim a handler signed off, or decide one they sent back again, beside any
    dispatch. The second waits for a busy provider as a dispatch does."""
    if claim["sign_off"]:
        end_claim(claim, new_graph())
        return
    claim_id = claim["claim_id"]
    with heard(partial(api.claim_heard, claim_id)):
        dispatch(new_graph, 1, None, [claim_id], resuming=True)


@app.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent's service is running."""
    return {"status": "ok"}


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, tasks: BackgroundTasks) -> dict[str, str]:
    """Carry on in the background with a paused claim a handler has answered."""
    new_graph = graphs()
    try:
        claim = answered(claim_id, new_graph())
    except CantResume as refused:
        raise HTTPException(HTTPStatus.CONFLICT, str(refused)) from refused
    tasks.add_task(carry_on_with, claim, new_graph)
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


def work_through(run: dict[str, Any]) -> bool:
    """Work a run's claims and record how it ended. Return whether it finished."""
    run_id = run["run_id"]
    try:
        new_graph = graphs(run["version"], run["kind"] == "evaluation")
        if run["round_id"] is not None:
            new_graph = tagged(new_graph, f"round-{run['round_id']}")
        finished = dispatch(new_graph, run["agents"], run_id, [])
    except Exception:
        log.exception(f"Run {run_id} failed")
        finished = False
    try:
        api.finish_run(run_id, "finished" if finished else "stopped")
    except api.Stopped:
        # Its round was stopped as the last claims finished.
        api.finish_run(run_id, "stopped")
        return False
    return finished


def tagged(new_graph: Callable[[], ClaimGraph], tag: str) -> Callable[[], ClaimGraph]:
    """Tag the traces of a round's claims with the round."""
    return lambda: new_graph().with_config(tags=[tag])


def work_run(body: DispatchIn | EvaluationIn) -> None:
    """Create a run and work its claims. The caller holds `running`, which this lets
    go of."""
    try:
        # A run whose end couldn't be recorded, as the backend was down.
        api.stop_open_runs()
        work_through(create_run(body))
    except (httpx.HTTPError, api.Refused):
        log.exception("The run couldn't be recorded")
    finally:
        running.release()


def start_run(body: DispatchIn | EvaluationIn) -> None:
    """Start a run in the background, or refuse while something else is going."""
    running.hold("An evaluation" if isinstance(body, EvaluationIn) else "A dispatch")
    threading.Thread(target=work_run, args=(body,), daemon=True).start()


def evaluate(work: dict[str, Any], claim_set: str) -> bool:
    """Run one of a round's evaluations, as part of the improver's own work."""
    return work_through(
        api.create_run("evaluation", claim_set, False, work["agents"], work["round_id"])
    )


def work_round(work: dict[str, Any], decision: dict[str, Any] | None) -> None:
    """Carry on with a round in the background, then let go of `running`."""
    try:
        improver.work_round(work, evaluate, new_saver, decision)
    except (httpx.HTTPError, api.Refused, api.Stopped):
        log.exception("The round's end couldn't be recorded")
    finally:
        running.release()


def start_round_work(
    record: Callable[[], dict[str, Any]], decision: dict[str, Any] | None
) -> None:
    """Record a start or a decision with the backend, then work the round. If either
    can't happen now, nothing is recorded."""
    running.hold("The improver's work on a round")
    try:
        work = record()
    except api.Refused as refused:
        running.release()
        raise HTTPException(refused.status, refused.detail) from refused
    except api.Stopped as stopped:
        running.release()
        raise HTTPException(HTTPStatus.CONFLICT, str(stopped)) from stopped
    except httpx.HTTPError:
        running.release()
        raise
    threading.Thread(target=work_round, args=(work, decision), daemon=True).start()


class RoundIn(BaseModel):
    handler_id: str


class ProposalDecisionIn(RoundIn):
    decision: Literal["approved", "rejected"]
    reason: str | None


@app.post("/rounds", operation_id="start_round", status_code=202)
def start_round(body: RoundIn) -> RoundIn:
    """Start a round of improvement in the background, unless one is open."""
    start_round_work(lambda: improver_api.create_round(body.handler_id), None)
    return body


@app.post(
    "/proposals/{proposal_id}/decision", operation_id="decide_proposal", status_code=202
)
def decide_proposal(proposal_id: int, body: ProposalDecisionIn) -> ProposalDecisionIn:
    """Record a handler's decision on a proposal, then let the improver carry on."""
    decision = body.model_dump()
    start_round_work(
        lambda: improver_api.record_proposal_decision(proposal_id, decision), decision
    )
    return body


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
