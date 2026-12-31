"""The Copilot's conversations: who may see them, one turn at a time, and how a turn
ends."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from backend import configuration, db
from backend.tests.tokens import DANA, MARCUS

ALL = "/api/copilot/conversations"
CARD = {
    "claim_id": "CLM-1003",
    "customer_name": "Grace Kim",
    "amount": 3750.0,
    "reason": "The surgery is covered.",
}
STEP = {
    "tool": "get_claim",
    "kind": "claims",
    "about": "CLM-1003",
    "asked": '{"claim_id": "CLM-1003"}',
}
DONE = {"state": "done", "result": "A claim.", "sources": []}
ANSWER = {"answer": "It's **held**.", "model_calls": 3, "cost": 0.002}


def begin(client, message="What needs me?", headers=DANA):
    reply = client.post(ALL, json={"message": message}, headers=headers)
    assert reply.status_code == 202, reply.text
    return reply.json()


def place(conversation):
    """Where a conversation's latest turn is."""
    turn_id = conversation["turns"][-1]["turn_id"]
    return f"{ALL}/{conversation['conversation_id']}/turns/{turn_id}"


def post(client, path, body, headers=DANA):
    return client.post(path, json=body, headers=headers)


def shown(client, conversation):
    path = f"{ALL}/{conversation['conversation_id']}"
    return client.get(path, headers=DANA).json()["turns"][-1]


def send(client, conversation, message="And now?"):
    path = f"{ALL}/{conversation['conversation_id']}/turns"
    return post(client, path, {"message": message})


def go_back(minutes):
    """Every turn has worked since this long ago."""
    then = datetime.now(UTC) - timedelta(minutes=minutes)
    with db.session() as database:
        database.execute(
            update(db.copilot_turns).values(working_since=then.isoformat())
        )


def test_a_conversation_starts_with_its_first_message(client):
    started = begin(client, "  What needs me?  ")
    assert started["title"] == "What needs me?"
    # It is also the id of a Runtime session.
    assert 33 <= len(started["conversation_id"]) <= 100
    (turn,) = started["turns"]
    assert (turn["message"], turn["state"], turn["steps"]) == (
        "What needs me?",
        "working",
        [],
    )
    work = client.get(f"{place(started)}/work", headers=DANA).json()
    assert work == {
        "message": "What needs me?",
        "confirmed": None,
        "setup": {"model": "openai/gpt-6-luna", "reasoning_effort": "low"},
    }


@pytest.mark.parametrize("message", ["", "  ", "x" * 4001])
def test_a_message_has_to_say_something(client, message):
    assert post(client, ALL, {"message": message}).status_code == 422


def test_the_model_in_the_environment_is_the_copilots(client, monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "a/free-one")
    setup = configuration.copilot_setup()
    assert (setup.model, setup.reasoning_effort) == ("a/free-one", "default")


def test_the_steps_show_as_they_happen(client):
    started = begin(client)
    step_id = post(client, f"{place(started)}/steps", STEP).json()["step_id"]
    (step,) = shown(client, started)["steps"]
    assert (step["state"], step["result"]) == ("working", None)
    assert {**step, **STEP} == step
    source = {"file": "plans.yaml", "system": "a", "owner": "b", "reviewed": "c"}
    ended = {**DONE, "sources": [source]}
    path = f"{place(started)}/steps/{step_id}/end"
    assert post(client, path, ended).status_code == 200
    (step,) = shown(client, started)["steps"]
    assert {**step, **ended} == step
    assert 0 <= step["seconds"] < 10
    assert post(client, f"{place(started)}/steps/99/end", ended).status_code == 404


def test_a_finished_turn_has_its_answer_and_what_it_took(client):
    started = begin(client)
    assert post(client, f"{place(started)}/finish", ANSWER).status_code == 200
    turn = shown(client, started)
    assert (turn["state"], turn["error"]) == ("done", None)
    assert {**turn, **ANSWER} == turn
    assert send(client, started).status_code == 202


def test_a_failed_turn_says_why_and_the_next_goes_ahead(client):
    started = begin(client)
    post(client, f"{place(started)}/steps", STEP)
    post(client, f"{place(started)}/fail", {"error": "The model didn't answer."})
    turn = shown(client, started)
    assert (turn["state"], turn["error"]) == ("failed", "The model didn't answer.")
    # Its step was cut off, so it isn't shown as working.
    assert turn["steps"][0]["state"] == "failed"
    again = send(client, started).json()
    assert [turn["message"] for turn in again["turns"]] == [
        "What needs me?",
        "And now?",
    ]


def test_a_confirmation_waits_until_it_is_answered(client):
    started = begin(client)
    assert post(client, f"{place(started)}/pause", CARD).status_code == 200
    turn = shown(client, started)
    assert (turn["state"], turn["confirmation"]) == ("waiting", CARD)
    refused = send(client, started)
    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        "Answer the confirmation first.",
    )
    answered = post(client, f"{place(started)}/answer", {"confirmed": True})
    assert answered.status_code == 202
    (turn,) = answered.json()["turns"]
    assert (turn["state"], turn["confirmation"]) == ("working", None)
    work = client.get(f"{place(started)}/work", headers=DANA).json()
    assert work["confirmed"] is True
    # A second payment in the same turn has an answer of its own.
    post(client, f"{place(started)}/pause", CARD)
    post(client, f"{place(started)}/answer", {"confirmed": False})
    work = client.get(f"{place(started)}/work", headers=DANA).json()
    assert work["confirmed"] is False


def test_only_a_waiting_turn_can_be_answered(client):
    started = begin(client)
    answer = post(client, f"{place(started)}/answer", {"confirmed": True})
    assert answer.status_code == 409


def test_a_second_message_is_refused_while_the_first_is_worked(client):
    started = begin(client)
    refused = send(client, started)
    assert refused.status_code == 409
    assert "still working" in refused.json()["detail"]
    # Another conversation isn't held up.
    begin(client, "Something else")


def at_once(times, ask):
    together = threading.Barrier(times)

    def one(_):
        together.wait()
        return ask().status_code

    with ThreadPoolExecutor(times) as pool:
        return sorted(pool.map(one, range(times)))


def test_of_two_messages_at_the_same_moment_one_goes_through(client):
    started = begin(client)
    post(client, f"{place(started)}/finish", ANSWER)
    assert at_once(4, lambda: send(client, started)) == [202, 409, 409, 409]
    with db.session() as database:
        count = select(func.count()).select_from(db.copilot_turns)
        assert database.execute(count).scalar() == 2


def test_of_two_answers_at_the_same_moment_one_goes_through(client):
    started = begin(client)
    post(client, f"{place(started)}/pause", CARD)
    path = f"{place(started)}/answer"
    codes = at_once(4, lambda: post(client, path, {"confirmed": True}))
    assert codes == [202, 409, 409, 409]


def test_a_turn_that_works_too_long_has_stopped(client):
    started = begin(client)
    step_id = post(client, f"{place(started)}/steps", STEP).json()["step_id"]
    go_back(19)
    assert shown(client, started)["state"] == "working"
    go_back(21)
    turn = shown(client, started)
    assert (turn["state"], turn["steps"][0]["state"]) == ("stopped", "failed")
    # If the Copilot comes back, it is told, and changes nothing.
    for path, body in (
        ("steps", STEP),
        (f"steps/{step_id}/end", DONE),
        ("pause", CARD),
        ("finish", ANSWER),
        ("fail", {"error": "Late."}),
    ):
        assert post(client, f"{place(started)}/{path}", body).status_code == 410, path
    assert client.get(f"{place(started)}/work", headers=DANA).status_code == 410
    assert shown(client, started) == turn
    assert send(client, started).status_code == 202


def test_a_waiting_turn_never_stops_and_its_time_starts_at_the_answer(client):
    started = begin(client)
    post(client, f"{place(started)}/pause", CARD)
    go_back(60 * 24)
    assert shown(client, started)["state"] == "waiting"
    post(client, f"{place(started)}/answer", {"confirmed": True})
    turn = shown(client, started)
    assert turn["state"] == "working"
    # The wait isn't the Copilot's time.
    assert turn["seconds"] < 10
    go_back(21)
    assert shown(client, started)["state"] == "stopped"


def test_a_conversation_is_its_handlers_alone(client):
    started = begin(client)
    whole = f"{ALL}/{started['conversation_id']}"
    assert client.get(whole, headers=MARCUS).status_code == 404
    assert client.get(ALL, headers=MARCUS).json() == []
    turn = place(started)
    assert client.get(f"{turn}/work", headers=MARCUS).status_code == 404
    post(client, f"{turn}/pause", CARD)
    for path, body in (
        (f"{whole}/turns", {"message": "Hello"}),
        (f"{turn}/answer", {"confirmed": True}),
        (f"{turn}/steps", STEP),
        (f"{turn}/steps/1/end", DONE),
        (f"{turn}/pause", CARD),
        (f"{turn}/finish", ANSWER),
        (f"{turn}/fail", {"error": "No."}),
    ):
        assert post(client, path, body, MARCUS).status_code == 404, path
    # Nor does a handler's own conversation open another's turn.
    own = begin(client, headers=MARCUS)
    other = turn.replace(started["conversation_id"], own["conversation_id"])
    assert post(client, f"{other}/answer", {"confirmed": True}, MARCUS).is_error
    assert shown(client, started)["state"] == "waiting"


def test_conversations_are_listed_newest_first(client):
    for message in ("First", "Second", "Third"):
        begin(client, message)
    begin(client, "Marcus's", MARCUS)
    listed = client.get(ALL, headers=DANA).json()
    assert [each["title"] for each in listed] == ["Third", "Second", "First"]


def test_a_reseed_clears_the_conversations(client):
    begin(client)
    db.reset()
    assert client.get(ALL, headers=DANA).json() == []
