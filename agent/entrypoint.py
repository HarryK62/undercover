"""The agent as an AgentCore app, on port 8080, which runs the same way on a laptop and
on AgentCore Runtime. The backend sends it payloads that each name an operation and
carry its inputs, and it does the work in the background.

Nothing happens as this is imported or as the app starts: on Runtime every session
starts from one snapshot, which would share a key or a connection between them all. The
agent gets ready on its first request instead."""

import logging
import os
import random
import secrets
import threading
from http import HTTPStatus
from typing import Any, ClassVar

from bedrock_agentcore import BedrockAgentCoreApp
from bedrock_agentcore.runtime import RequestContext
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.exceptions import HTTPException

from agent import api, identity, work
from agent.harness import CantResume

logging.getLogger("agent").setLevel(logging.INFO)

app = BedrockAgentCoreApp()

getting_ready = threading.Lock()
ready = threading.Event()


class Operation(BaseModel):
    """One of the agent's operations, with its inputs. None is optional."""

    model_config = ConfigDict(extra="forbid", strict=True)
    answer: ClassVar[dict[str, bool]] = {"accepted": True}

    def run(self) -> None:
        """Take the work, or raise CantTake or CantResume."""
        raise NotImplementedError


class Health(Operation):
    answer = {"healthy": True}

    def run(self) -> None:
        """Nothing more: a request is only answered once the agent is ready."""


class WorkRun(Operation):
    run_id: int

    def run(self) -> None:
        work.start_run(app, self.run_id)


class WorkRound(Operation):
    round_id: int

    def run(self) -> None:
        work.start_round(app, self.round_id)


class CarryRoundOn(WorkRound):
    proposal_id: int

    def run(self) -> None:
        work.carry_round_on(app, self.round_id, self.proposal_id)


class ResumeClaim(Operation):
    claim_id: str

    def run(self) -> None:
        work.resume_claim(app, self.claim_id)


OPERATIONS: dict[str, type[Operation]] = {
    "health": Health,
    "work_run": WorkRun,
    "work_round": WorkRound,
    "carry_round_on": CarryRoundOn,
    "resume_claim": ResumeClaim,
}


def check_key(context: RequestContext) -> None:
    """Refuse a request without the agent's key. On Runtime AWS has checked the caller
    before the request gets here, so there is no key to look for."""
    if identity.on_runtime():
        return
    key = os.environ.get(api.KEY)
    given = (context.request_headers or {}).get("Authorization", "")
    if not key or not secrets.compare_digest(given.encode(), f"Bearer {key}".encode()):
        raise HTTPException(HTTPStatus.UNAUTHORIZED, "This needs the agent's key")


def read(payload: Any) -> Operation:
    """The operation a payload asks for, or a 400 that says what is wrong with it."""
    if not isinstance(payload, dict):
        raise HTTPException(HTTPStatus.BAD_REQUEST, "The payload isn't an object")
    inputs = {**payload}
    name = inputs.pop("operation", None)
    if not isinstance(name, str) or name not in OPERATIONS:
        known = ", ".join(OPERATIONS)
        message = f"There is no operation {name!r}. The operations are {known}."
        raise HTTPException(HTTPStatus.BAD_REQUEST, message)
    try:
        return OPERATIONS[name].model_validate(inputs)
    except ValidationError as error:
        wrong = "; ".join(f"{e['loc'][0]}: {e['msg']}" for e in error.errors())
        raise HTTPException(HTTPStatus.BAD_REQUEST, f"{name}: {wrong}") from error


def get_ready() -> None:
    """Get the agent ready, once in its process. If it fails, the request that asked is
    answered with the error, and the next one tries again."""
    with getting_ready:
        if ready.is_set():
            return
        if identity.on_runtime():
            # Every session's snapshot has the same random numbers to come.
            random.seed()
            identity.fetch_credentials()
        if not os.environ.get(api.KEY):
            raise RuntimeError(
                f"{api.KEY} is missing. Add it to .env, as the backend refuses the "
                "agent without it."
            )
        # Opens the checkpointer's pool.
        work.new_saver()
        ready.set()


@app.entrypoint
def invoke(payload: Any, context: RequestContext) -> dict[str, Any]:
    """Answer one request: that the agent has taken the work, or why it can't."""
    if payload != {"operation": "health"}:
        check_key(context)
    operation = read(payload)
    get_ready()
    try:
        operation.run()
    except (work.CantTake, CantResume) as refused:
        return {"refused": str(refused)}
    return operation.answer
