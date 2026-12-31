"""A handler talking to the Copilot in the tests, through our app, with a stub model."""

import json

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field

from agent import copilot
from agent.copilot_api import App
from agent.copilot_tools import TurnContext
from agent.tests.stubs import StubModel
from backend.tests.decisions import decide
from backend.tests.tokens import DANA

ALL = "/api/copilot/conversations"
LOOK = ("get_claim", {"claim_id": "CLM-1003"})
SIGN = ("sign_off", {"claim_id": "CLM-1003"})
HELD = {"CLM-1003": 3750.0, "CLM-1009": 1800.0}


class Listener(StubModel):
    """A stub model that keeps every message it was sent."""

    heard: list[list] = Field(default_factory=list)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.heard.append(list(messages))
        return super()._generate(messages, stop, run_manager, **kwargs)


def says(*turns, cost=0.001, failures=()):
    """A model that takes each turn in order: text is an answer, a list is the tool
    calls of one message, and one call needn't be in a list."""
    messages = []
    for i, turn in enumerate(turns):
        usage = {"token_usage": {"cost": cost}}
        if isinstance(turn, str):
            messages.append(AIMessage(turn, response_metadata=usage))
            continue
        asked = turn if isinstance(turn, list) else [turn]
        made = [
            {"name": name, "args": args, "id": f"call-{i}-{j}"}
            for j, (name, args) in enumerate(asked)
        ]
        messages.append(AIMessage("", tool_calls=made, response_metadata=usage))
    return Listener(messages=iter(messages), failures=list(failures))


def hold(client, *claim_ids):
    """Have claims wait for a sign-off."""
    for claim_id in claim_ids or HELD:
        client.post(f"/api/claims/{claim_id}/start", json={"run_id": None})
        reply = decide(client, claim_id, "approve", HELD[claim_id])
        assert reply.json()["status"] == "awaiting_signoff", reply.text


class Talk:
    """One conversation, worked by a graph built afresh for each turn, on one saved
    state."""

    def __init__(self, client, headers=DANA):
        self.client = client
        self.headers = headers
        self.sign_in = headers["Authorization"].removeprefix("Bearer ")
        self.saver = InMemorySaver()
        self.store = None
        self.path = ""

    def post(self, path, body):
        reply = self.client.post(path, json=body, headers=self.headers)
        assert reply.is_success, reply.text
        return reply.json()

    def turn(self):
        """The latest turn, as the sidebar shows it."""
        reply = self.client.get(self.path, headers=self.headers).json()
        return reply["turns"][-1]

    def cards(self):
        return [
            (step["tool"], step["about"], step["state"])
            for step in self.turn()["steps"]
        ]

    def context(self):
        turn_id = self.turn()["turn_id"]
        app = App(self.sign_in, self.path.rpartition("/")[2], turn_id)
        return TurnContext(app, app.get_me())

    def carry_on(self, llm):
        """Work the turn in hand, as the Copilot's app does."""
        context = self.context()
        graph = copilot.copilot_graph(llm, self.saver, self.store)
        state = copilot.work_turn(graph, context, context.app.get_turn_work())
        if state["card"]:
            context.app.pause_turn(state["card"])
        else:
            context.app.finish_turn(
                state["messages"][-1].text, state["model_calls"], state["cost"]
            )
        return state

    def begin(self, message):
        """Send a message, for the Copilot to work."""
        if self.path:
            self.post(f"{self.path}/turns", {"message": message})
        else:
            made = self.post(ALL, {"message": message})
            self.path = f"{ALL}/{made['conversation_id']}"

    def ask(self, message, llm):
        self.begin(message)
        return self.carry_on(llm)

    def answer(self, confirmed, llm):
        turn_id = self.turn()["turn_id"]
        self.post(f"{self.path}/turns/{turn_id}/answer", {"confirmed": confirmed})
        return self.carry_on(llm)


def results(llm):
    """What the model was told by the tools before its latest call."""
    told = []
    for message in reversed(llm.heard[-1]):
        if message.type != "tool":
            break
        told.insert(0, message.text)
    return told


def result(llm):
    """The latest tool's answer, read as JSON."""
    return json.loads(results(llm)[-1])
