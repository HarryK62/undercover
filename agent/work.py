"""The agent's work: a dispatch, an evaluation or a round of the improver, one at a
time, and a claim a handler has answered on, beside them. Each piece runs on a thread of
its own, and is a task of the AgentCore app until it ends."""

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import cache, partial
from typing import Any, Literal

import httpx
from bedrock_agentcore import BedrockAgentCoreApp

from agent import api, improver, improver_api
from agent.dispatcher import dispatch
from agent.harness import (
    ClaimGraph,
    Saver,
    answered,
    claim_graphs,
    end_claim,
    model,
    savers,
)

log = logging.getLogger(__name__)

type Kind = Literal["dispatch", "evaluation"]

building = threading.Lock()
# How often the backend hears that some work is still going. It allows five minutes.
SPEAK_EVERY = 60.0


class CantTake(Exception):
    """The agent can't take some work now, and why."""


class OneAtATime:
    """The agent's one place for work: a dispatch, an evaluation or a stretch of the
    improver's work on a round."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.doing = ""

    def hold(self, what: str) -> None:
        """Take the place, or refuse, saying what has it."""
        if not self.lock.acquire(blocking=False):
            raise CantTake(
                f"{self.doing} is already running. Try again when it has finished."
            )
        self.doing = what

    def release(self) -> None:
        self.lock.release()


running = OneAtATime()


def in_background(
    app: BedrockAgentCoreApp, name: str, work: Callable[[], None]
) -> None:
    """Do some work on a thread of its own. While it is registered as a task the app's
    ping says it is busy, so Runtime keeps the session."""
    task = app.add_async_task(name)

    def run() -> None:
        try:
            work()
        # Nothing waits for the thread, so its error goes to the log.
        except Exception:
            log.exception(f"{name} failed")
        finally:
            app.complete_async_task(task)

    try:
        threading.Thread(target=run, daemon=True).start()
    except RuntimeError:
        app.complete_async_task(task)
        raise


# What compiles the claim graph of each version used since the process started, and
# whether it's for evaluations, which have no memory.
built: dict[tuple[int, bool], Callable[[], ClaimGraph]] = {}


@cache
def shared_savers() -> Callable[[], Saver]:
    """The checkpointers, built once, so the process has one pool of connections."""
    return savers()


def new_saver() -> Saver:
    """A checkpointer for the improver. Only one thread at a time opens the pool,
    since two can't set up the checkpointer's tables at once."""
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


def resume_claim(app: BedrockAgentCoreApp, claim_id: str) -> None:
    """Carry on with a paused claim a handler has answered."""
    new_graph = graphs()
    claim = answered(claim_id, new_graph())
    in_background(app, claim_id, partial(carry_on_with, claim, new_graph))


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


def work_run(kind: Kind, claim_set: str | None, tiny: bool, agents: int) -> None:
    """Create a run and work its claims."""
    try:
        # A run whose end couldn't be recorded, as the backend was down.
        api.stop_open_runs()
        work_through(api.create_run(kind, claim_set, tiny, agents))
    finally:
        running.release()


def start_run(
    app: BedrockAgentCoreApp, claim_set: str | None, tiny: bool, agents: int
) -> None:
    """Start a dispatch, or an evaluation of a set, unless something else is going."""
    kind: Kind = "evaluation" if claim_set else "dispatch"
    name = "An evaluation" if claim_set else "A dispatch"
    running.hold(name)
    in_background(app, name, partial(work_run, kind, claim_set, tiny, agents))


def evaluate(work: dict[str, Any], claim_set: str) -> bool:
    """Run one of a round's evaluations, as part of the improver's own work."""
    return work_through(
        api.create_run("evaluation", claim_set, False, work["agents"], work["round_id"])
    )


def work_round(work: dict[str, Any], decision: dict[str, Any] | None) -> None:
    try:
        improver.work_round(work, evaluate, new_saver, decision)
    finally:
        running.release()


def start_round_work(
    app: BedrockAgentCoreApp,
    record: Callable[[], dict[str, Any]],
    decision: dict[str, Any] | None,
) -> None:
    """Record a start or a decision with the backend, then work the round. If either
    can't happen now, nothing is recorded."""
    running.hold("The improver's work on a round")
    try:
        work = record()
    except api.Refused as refused:
        running.release()
        raise CantTake(refused.detail) from refused
    except (api.Stopped, httpx.HTTPError):
        running.release()
        raise
    in_background(app, f"Round {work['round_id']}", partial(work_round, work, decision))


def start_round(app: BedrockAgentCoreApp, handler_id: str) -> None:
    """Start a round of improvement, unless one is open."""
    start_round_work(app, partial(improver_api.create_round, handler_id), None)


def decide_proposal(
    app: BedrockAgentCoreApp, proposal_id: int, decision: dict[str, Any]
) -> None:
    """Record a handler's decision on a proposal, then let the improver carry on."""
    record = partial(improver_api.record_proposal_decision, proposal_id, decision)
    start_round_work(app, record, decision)
