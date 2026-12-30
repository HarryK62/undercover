"""The agent's work: a dispatch, an evaluation, a round of the improver, or a claim a
handler has answered on. Each piece runs on a thread of its own, and is a task of the
AgentCore app until it ends. The app keeps the first three to one at a time."""

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import cache, partial
from http import HTTPStatus
from typing import Any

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

building = threading.Lock()
# Why a run stopped, if nothing in it failed.
UNREACHED = "The agent didn't reach every claim."
# How often the backend hears that some work is still going. It allows five minutes.
SPEAK_EVERY = 60.0


class CantTake(Exception):
    """The agent can't take some work now, and why."""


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
            except api.Stopped as stopped:
                log.info(str(stopped))
                return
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
        if finished:
            api.finish_run(run_id, "finished")
        else:
            api.finish_run(run_id, "stopped", UNREACHED)
    except api.Stopped as stopped:
        # The app stopped it, or a handler its round.
        log.info(f"Run {run_id}: {stopped}")
        return False
    except Exception as error:
        log.exception(f"Run {run_id} failed")
        reason = f"The agent failed ({type(error).__name__})."
        api.finish_run(run_id, "stopped", reason)
        return False
    return finished


def tagged(new_graph: Callable[[], ClaimGraph], tag: str) -> Callable[[], ClaimGraph]:
    """Tag the traces of a round's claims with the round."""
    return lambda: new_graph().with_config(tags=[tag])


@contextmanager
def taking() -> Iterator[None]:
    """Refuse work the backend says isn't there to be done."""
    try:
        yield
    except api.Stopped as stopped:
        raise CantTake(str(stopped)) from stopped
    except api.Refused as refused:
        if refused.status not in (HTTPStatus.NOT_FOUND, HTTPStatus.CONFLICT):
            raise
        raise CantTake(refused.detail) from refused


def work_run(run: dict[str, Any]) -> None:
    with heard(partial(api.run_heard, run["run_id"])):
        work_through(run)


def start_run(app: BedrockAgentCoreApp, run_id: int) -> None:
    """Work a dispatch or an evaluation the app has created."""
    with taking():
        run = api.get_run(run_id)
    if run["status"] != "running":
        raise CantTake(f"Run {run_id} is {run['status']}")
    in_background(app, f"Run {run_id}", partial(work_run, run))


def evaluate(work: dict[str, Any], claim_set: str) -> bool:
    """Run one of a round's evaluations, as part of the improver's own work."""
    return work_through(api.create_run(work["round_id"], claim_set, work["agents"]))


def work_round(work: dict[str, Any], decision: dict[str, Any] | None) -> None:
    # The round's evaluations are part of it, so this speaks for them too.
    with heard(partial(improver_api.round_heard, work["round_id"])):
        improver.work_round(work, evaluate, new_saver, decision)


def start_round(app: BedrockAgentCoreApp, round_id: int) -> None:
    """Work a round the app has created."""
    with taking():
        work = improver_api.get_round_work(round_id)
    in_background(app, f"Round {round_id}", partial(work_round, work, None))


def carry_round_on(app: BedrockAgentCoreApp, round_id: int, proposal_id: int) -> None:
    """Carry on with a round after a handler's review of its proposal."""
    with taking():
        work = improver_api.get_round_work(round_id)
        decision = improver_api.get_review(round_id, proposal_id)
    in_background(app, f"Round {round_id}", partial(work_round, work, decision))
