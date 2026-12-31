"""The agent as an AgentCore app, on port 8080, which runs the same way on a laptop and
on AgentCore Runtime. The backend sends it payloads that each name an operation and
carry its inputs, and it does the work in the background.

Nothing happens as this is imported or as the app starts: on Runtime every session
starts from one snapshot, which would share a key or a connection between them all. The
agent gets ready on its first request instead."""

import logging
import os
import secrets
import threading
from http import HTTPStatus
from typing import Any

from bedrock_agentcore import BedrockAgentCoreApp
from bedrock_agentcore.runtime import RequestContext
from starlette.exceptions import HTTPException

from agent import api, identity, requests, work
from agent.harness import CantResume

logging.getLogger("agent").setLevel(logging.INFO)

app = BedrockAgentCoreApp()

getting_ready = threading.Lock()
ready = threading.Event()

CREDENTIALS = ("OPENROUTER_API_KEY", api.KEY, "DATABASE_URL")


class WorkRun(requests.Operation):
    run_id: int

    def run(self) -> None:
        work.start_run(app, self.run_id)


class WorkRound(requests.Operation):
    round_id: int

    def run(self) -> None:
        work.start_round(app, self.round_id)


class CarryRoundOn(WorkRound):
    proposal_id: int

    def run(self) -> None:
        work.carry_round_on(app, self.round_id, self.proposal_id)


class ResumeClaim(requests.Operation):
    claim_id: str

    def run(self) -> None:
        work.resume_claim(app, self.claim_id)


OPERATIONS: dict[str, type[requests.Operation]] = {
    "health": requests.Health,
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


def prepare() -> None:
    """Check that the agent's key is there, and open the checkpointer's pool."""
    if not os.environ.get(api.KEY):
        raise RuntimeError(
            f"{api.KEY} is missing. Add it to .env, as the backend refuses the "
            "agent without it."
        )
    work.new_saver()


@app.entrypoint
def invoke(payload: Any, context: RequestContext) -> dict[str, Any]:
    """Answer one request: that the agent has taken the work, or why it can't."""
    if payload != {"operation": "health"}:
        check_key(context)
    operation = requests.read(payload, OPERATIONS)
    requests.get_ready(ready, getting_ready, CREDENTIALS, prepare)
    try:
        operation.run()
    except (work.CantTake, CantResume) as refused:
        return {"refused": str(refused)}
    return operation.answer
