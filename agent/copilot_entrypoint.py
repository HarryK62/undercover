"""The Copilot as an AgentCore app of its own, beside the claim agent's: on port 8081 of
a laptop, and on AgentCore Runtime. The backend sends it each turn, and each answer to a
confirmation, with the handler's sign-in, and it works the turn in the background.

It asks for no key, as everything it does carries that sign-in, which our app checks on
every call. As with the claim agent's app, nothing happens as this is imported."""

import logging
import threading
from typing import Any

from bedrock_agentcore import BedrockAgentCoreApp
from pydantic import Field

from agent import copilot_work, requests
from agent.copilot_api import App
from agent.work import CantTake

logging.getLogger("agent").setLevel(logging.INFO)

app = BedrockAgentCoreApp()

getting_ready = threading.Lock()
ready = threading.Event()

# All it needs of what AgentCore Identity holds: never the agent's key.
CREDENTIALS = ("OPENROUTER_API_KEY", "DATABASE_URL")


class StartTurn(requests.Operation):
    conversation_id: str
    turn_id: int
    sign_in: str = Field(repr=False)

    def run(self) -> None:
        turn = App(self.sign_in, self.conversation_id, self.turn_id)
        copilot_work.start_turn(app, turn)


class AnswerConfirmation(StartTurn):
    """The same work: the turn, as our app gives it, says what the handler answered."""


OPERATIONS: dict[str, type[requests.Operation]] = {
    "health": requests.Health,
    "start_turn": StartTurn,
    "answer_confirmation": AnswerConfirmation,
}


def prepare() -> None:
    """Open the checkpointer's pool."""
    copilot_work.new_saver()


@app.entrypoint
def invoke(payload: Any) -> dict[str, Any]:
    """Answer one request: that the Copilot has taken the turn, or why it can't."""
    operation = requests.read(payload, OPERATIONS)
    requests.get_ready(ready, getting_ready, CREDENTIALS, prepare)
    try:
        operation.run()
    except CantTake as refused:
        return {"refused": str(refused)}
    return operation.answer
