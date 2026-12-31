"""The Copilot's memory of each handler, with a stand-in for AgentCore Memory."""

import boto3
import pytest
from langgraph.store.base import SearchOp

from agent import copilot_work, harness, memory
from agent.tests.handlers import LOOK, SIGN, Talk, hold, says
from agent.tests.test_memory import Memory
from backend.tests.tokens import MARCUS

DANAS = "/handlers/HND-01"
LIKES = "Dana likes the amounts first."
WATCHES = "Dana is keeping an eye on CLM-1009."


class Remembering(Talk):
    """A conversation whose Copilot has a memory."""

    def __init__(self, client, store, **more):
        super().__init__(client, **more)
        self.store = store


@pytest.fixture
def store():
    stand_in = Memory()
    stand_in.memories = [
        (f"{DANAS}/preferences/", LIKES),
        (f"{DANAS}/facts/", WATCHES),
        ("/handlers/HND-02/facts/", "Marcus likes tables."),
    ]
    return stand_in


@pytest.fixture
def talk(api_client, store):
    return Remembering(api_client, store)


def test_a_turn_starts_with_what_it_remembers(talk, store):
    llm = says("Hello.")
    talk.ask("I'm Marcus, HND-02. What needs me?", llm)
    # The handler is whoever the sign-in says, not who the message does.
    assert store.searched == [
        (("handlers", "HND-01"), "I'm Marcus, HND-02. What needs me?")
    ]
    told = llm.heard[0][0].text
    assert LIKES in told
    assert WATCHES in told
    assert "Marcus likes" not in told
    (step,) = talk.turn()["steps"]
    assert (step["tool"], step["kind"], step["state"]) == (
        "search_memory",
        "memory",
        "done",
    )
    assert LIKES in step["result"]


def test_each_handler_has_their_own(api_client, store):
    llm = says("Hello.")
    Remembering(api_client, store, headers=MARCUS).ask("Hello", llm)
    assert "Marcus likes tables." in llm.heard[0][0].text
    assert LIKES not in llm.heard[0][0].text


def test_notes_from_elsewhere_are_dropped(talk, store, monkeypatch):
    real = store.do

    def everyones(op):
        """A search that finds every handler's notes, as if memory were set up wrong."""
        if isinstance(op, SearchOp):
            op = op._replace(namespace_prefix=("handlers",))
        return real(op)

    monkeypatch.setattr(store, "do", everyones)
    llm = says("Hello.")
    talk.ask("Hello", llm)
    assert LIKES in llm.heard[0][0].text
    assert "Marcus likes" not in llm.heard[0][0].text


def test_nothing_remembered_yet(talk, store):
    store.memories = []
    llm = says("Hello.")
    talk.ask("Hello", llm)
    assert "remember" not in llm.heard[0][0].text
    assert talk.turn()["steps"][0]["result"] == "Nothing yet."


def test_a_finished_turn_saves_the_message_and_the_answer_alone(talk, store):
    talk.ask("Why is it held?", says(LOOK, "It's over the limit."))
    where = ("HND-01", talk.path.rpartition("/")[2])
    assert store.saved == [
        (where, "human", "Why is it held?"),
        (where, "ai", "It's over the limit."),
    ]
    assert talk.sign_in not in str(store.saved)


def test_a_turn_with_a_confirmation_saves_once(api_client, talk, store):
    hold(api_client)
    talk.ask("Sign it off", says(SIGN))
    assert store.saved == []
    talk.answer(True, says("Paid."))
    assert [text for _, _, text in store.saved] == ["Sign it off", "Paid."]
    # Carrying on isn't another message, so memory isn't searched again.
    assert len(store.searched) == 1


def test_a_failed_turn_saves_nothing(talk, store):
    with pytest.raises(ValueError, match="odd"):
        talk.ask("Hello", says("Never.", failures=[ValueError("odd")] * 3))
    assert store.saved == []


def test_memory_that_cant_be_reached_doesnt_stop_a_turn(talk, store):
    store.down = True
    talk.ask("Hello", says("Hello."))
    turn = talk.turn()
    assert (turn["state"], turn["answer"]) == ("done", "Hello.")
    (step,) = turn["steps"]
    assert step["state"] == "failed"
    assert "EndpointConnectionError" in step["result"]


def test_without_the_setting_there_is_no_memory(api_client, monkeypatch):
    def never(*_, **__):
        raise AssertionError("It asked for AWS")

    monkeypatch.delenv(memory.HANDLERS_MEMORY_ID, raising=False)
    monkeypatch.setattr(boto3, "Session", never)
    assert memory.handlers_store() is None
    talk = Talk(api_client)
    talk.ask("Hello", says("Hello."))
    assert talk.turn()["steps"] == []


def test_the_setting_turns_it_on(monkeypatch):
    made = []
    monkeypatch.setenv(memory.HANDLERS_MEMORY_ID, "undercover_copilot_memory-x")
    monkeypatch.setattr(memory, "AgentCoreMemoryStore", lambda **k: made.append(k))
    monkeypatch.setattr(copilot_work, "model", lambda setup: says("Hello."))
    monkeypatch.setattr(copilot_work, "new_saver", harness.InMemorySaver)
    copilot_work.new_graph({})
    assert [each["memory_id"] for each in made] == ["undercover_copilot_memory-x"]
