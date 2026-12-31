"""The Copilot's work: one turn of a conversation, on a thread of its own, which is a
task of its AgentCore app until the turn ends or waits for the handler."""

import logging
import threading
from collections.abc import Callable
from functools import cache, partial
from typing import Any

from bedrock_agentcore import BedrockAgentCoreApp

from agent import api, memory
from agent.copilot import CopilotGraph, NotPaused, TooManyModelCalls, copilot_graph
from agent.copilot import work_turn as run_turn
from agent.copilot_api import App
from agent.copilot_tools import TurnContext, retried
from agent.harness import Saver, model, savers
from agent.work import CantTake, in_background

log = logging.getLogger(__name__)

# Beside the backend's and the claim agent's four each, within Supabase's 15.
POOL_SIZE = 2

opening = threading.Lock()


@cache
def shared_savers() -> Callable[[], Saver]:
    return savers(POOL_SIZE)


def new_saver() -> Saver:
    """A checkpointer for one turn, on the process's one pool of connections. Only one
    thread at a time opens the pool."""
    with opening:
        return shared_savers()()


def new_graph(setup: dict[str, Any]) -> CopilotGraph:
    return copilot_graph(model(setup), new_saver(), memory.handlers_store())


def why(error: Exception) -> str:
    """What the handler is told of a turn that failed."""
    if isinstance(error, (TooManyModelCalls, NotPaused)):
        return str(error)
    if isinstance(error, api.Refused):
        return error.detail or str(error)
    return f"Something went wrong ({type(error).__name__}). Please try again."


def end_turn(app: App, state: dict[str, Any]) -> None:
    """Tell our app how a turn ended: waiting for a confirmation, or answered."""
    if state["card"]:
        app.pause_turn(state["card"])
    else:
        answer = state["messages"][-1].text
        app.finish_turn(answer, state["model_calls"], state["cost"])


def work_turn(turn: TurnContext, work: dict[str, Any]) -> None:
    app = turn.app
    try:
        state = run_turn(new_graph(work["setup"]), turn, work)
        retried(partial(end_turn, app, state))
    except api.Stopped as stopped:
        log.info(str(stopped))
    except Exception as error:
        log.exception(f"Turn {app.turn_id} failed")
        retried(partial(app.fail_turn, why(error)))


def start_turn(server: BedrockAgentCoreApp, app: App) -> None:
    """Take a turn, once our app has said who is signed in and that the turn is theirs.
    If it refuses either, nothing is loaded and no model is called."""
    try:
        handler = app.get_me()
        work = app.get_turn_work()
    except (api.Refused, api.Stopped) as refused:
        reason = getattr(refused, "detail", "") or str(refused)
        raise CantTake(reason) from refused
    turn = TurnContext(app, handler)
    in_background(server, f"Turn {app.turn_id}", partial(work_turn, turn, work))
