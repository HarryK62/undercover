"""The Copilot's AgentCore app: its payloads, how it gets ready, and its turns as our
app sends them."""

import json
import os
import random
import subprocess
import sys
import threading

import pytest
from starlette.testclient import TestClient

from agent import api, copilot, copilot_entrypoint, copilot_work, harness, identity
from agent.tests.asking import wait_for
from agent.tests.handlers import ALL, LOOK, SIGN, hold, says
from backend import copilot_service
from backend.agent_service import check_taken
from backend.tests.tokens import DANA, MARCUS

SIGN_IN = "a.sign-in.of-hers"
TURN = {"conversation_id": "copilot-1", "turn_id": 4, "sign_in": SIGN_IN}


@pytest.fixture
def app():
    with TestClient(copilot_entrypoint.app) as client:
        yield client


@pytest.fixture
def asked(app):
    """Send the Copilot a payload, and get its status and answer."""

    def ask(operation, **inputs):
        payload = {"operation": operation, **inputs}
        reply = app.post("/invocations", json=payload)
        return reply.status_code, reply.json()

    return ask


@pytest.fixture
def getting_ready(copilot_ready, monkeypatch):
    """The Copilot before its first request, and what it does to get ready."""
    copilot_ready.clear()
    done = []
    monkeypatch.setattr(copilot_work, "new_saver", lambda: done.append("pool"))
    return done


@pytest.fixture
def models(monkeypatch):
    """The model for each turn, in order."""
    turns = []
    monkeypatch.setattr(copilot_work, "model", lambda setup: turns.pop(0))
    return turns


@pytest.fixture
def dashboard(api_client, asked, models, monkeypatch):
    """Our app with the Copilot itself behind it."""
    saver = harness.InMemorySaver()
    monkeypatch.setattr(copilot_work, "new_saver", lambda: saver)

    def start(operation, conversation_id, turn_id, sign_in):
        given = {"conversation_id": conversation_id, "turn_id": turn_id}
        status, answer = asked(operation, **given, sign_in=sign_in)
        assert status == 200, answer
        check_taken(json.dumps(answer), "Copilot")

    monkeypatch.setattr(copilot_service, "start", start)
    return api_client


def idle():
    return copilot_entrypoint.app.get_current_ping_status() == "Healthy"


def ended(client, reply):
    """The latest turn of a conversation, once the Copilot has done with it."""
    assert reply.status_code == 202, reply.text
    wait_for(idle)
    path = f"{ALL}/{reply.json()['conversation_id']}"
    return client.get(path, headers=DANA).json()["turns"][-1]


def begin(client, message="Hello"):
    return client.post(ALL, json={"message": message}, headers=DANA)


def test_importing_it_opens_nothing():
    look = """
import threading, socket
def refuse(*_): raise AssertionError("opened a connection")
socket.socket.connect = refuse
from agent import copilot_context, copilot_entrypoint, copilot_work
assert threading.active_count() == 1, threading.enumerate()
assert not copilot_entrypoint.ready.is_set()
assert copilot_work.shared_savers.cache_info().currsize == 0
assert copilot_context.lookups.cache_info().currsize == 0
"""
    env = {**os.environ, "DATABASE_URL": "postgresql://nobody@127.0.0.1:1/none"}
    ran = subprocess.run(  # noqa: S603
        [sys.executable, "-c", look],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr


@pytest.mark.parametrize(
    ("payload", "said"),
    [
        ({"operation": "work_run", "run_id": 1}, "There is no operation 'work_run'"),
        ({"operation": "start_turn", **TURN, "turn_id": "4"}, "valid integer"),
        ({"operation": "start_turn", **TURN, "extra": 1}, "extra: Extra inputs"),
        (
            {"operation": "answer_confirmation", "sign_in": SIGN_IN},
            "conversation_id: Field required",
        ),
        (
            {"operation": "start_turn", **TURN, "sign_in": [SIGN_IN]},
            "sign_in: Input should be a valid string",
        ),
        ([SIGN_IN], "The payload isn't an object"),
    ],
)
def test_a_wrong_payload_is_refused_without_repeating_the_sign_in(
    app, payload, said, caplog
):
    reply = app.post("/invocations", json=payload)
    assert reply.status_code == 400
    assert said in reply.json()["error"]
    assert SIGN_IN not in reply.text + caplog.text


def test_the_health_check_needs_no_key(app, asked, getting_ready):
    assert app.get("/ping").json()["status"] == "Healthy"
    assert getting_ready == []
    for _ in range(2):
        assert asked("health") == (200, {"healthy": True})
    assert getting_ready == ["pool"]


def test_on_runtime_it_fetches_only_what_it_needs(asked, getting_ready, monkeypatch):
    fetched = []
    for name in ("OPENROUTER_API_KEY", "UNDERCOVER_API_KEY", "DATABASE_URL"):
        monkeypatch.setenv(f"AGENTCORE_CREDENTIAL_{name}_NAME", f"undercover-{name}")
        monkeypatch.setenv(name, "")

    def fetch(provider):
        fetched.append(provider)
        return f"the value of {provider}"

    monkeypatch.setattr(identity, "fetch", fetch)
    monkeypatch.setattr(random, "seed", lambda: getting_ready.append("seed"))
    assert asked("health") == (200, {"healthy": True})
    assert sorted(fetched) == [
        "undercover-DATABASE_URL",
        "undercover-OPENROUTER_API_KEY",
    ]
    assert os.environ["UNDERCOVER_API_KEY"] == ""
    assert getting_ready == ["seed", "pool"]


def test_its_pool_holds_two_connections(monkeypatch):
    sizes = []

    class Pool:
        def open(self):
            raise ConnectionError("Supabase is down")

        def close(self):
            pass

    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    monkeypatch.setattr(
        harness, "postgres_pool", lambda url, size: sizes.append(size) or Pool()
    )
    with pytest.raises(ConnectionError):
        copilot_work.new_saver()
    assert sizes == [2]


def test_a_turn_is_worked_in_the_background(dashboard, models):
    models.append(says(LOOK, "It's held."))
    turn = ended(dashboard, begin(dashboard))
    assert (turn["state"], turn["answer"]) == ("done", "It's held.")
    assert [step["tool"] for step in turn["steps"]] == ["get_claim"]


def test_the_app_is_busy_while_it_works(dashboard, models, monkeypatch):
    go_on, seen = threading.Event(), []
    real = copilot_work.App.get_claim

    def slow(self, claim_id):
        seen.append(copilot_entrypoint.app.get_current_ping_status())
        go_on.wait(10)
        return real(self, claim_id)

    monkeypatch.setattr(copilot_work.App, "get_claim", slow)
    models.append(says(LOOK, "Done."))
    reply = begin(dashboard)
    # The dashboard has its answer while the turn goes on.
    assert reply.json()["turns"][0]["state"] == "working"
    wait_for(lambda: seen)
    assert seen == ["HealthyBusy"]
    go_on.set()
    assert ended(dashboard, reply)["state"] == "done"


def test_a_pause_is_answered_through_our_app(dashboard, models):
    hold(dashboard)
    models.extend([says(SIGN), says("Paid.")])
    reply = begin(dashboard, "Sign off CLM-1003")
    turn = ended(dashboard, reply)
    assert (turn["state"], turn["confirmation"]["amount"]) == ("waiting", 3750)
    # Waiting isn't work, so the session may end.
    assert idle()
    path = f"{ALL}/{reply.json()['conversation_id']}/turns/{turn['turn_id']}/answer"
    answered = dashboard.post(path, json={"confirmed": True}, headers=DANA)
    assert ended(dashboard, answered)["answer"] == "Paid."
    assert dashboard.get("/api/claims/CLM-1003").json()["payment"]["amount"] == 3750


@pytest.mark.parametrize(
    ("failure", "said"),
    [
        (says(*[LOOK] * 26), "The Copilot stopped after 25 model calls"),
        (says("Never.", failures=[ValueError("odd")] * 3), "went wrong (ValueError)"),
    ],
    ids=["too many calls", "the model"],
)
def test_a_turn_that_fails_says_why_and_the_next_goes_on(
    dashboard, models, failure, said
):
    models.extend([failure, says("Hello again.")])
    reply = begin(dashboard)
    turn = ended(dashboard, reply)
    assert turn["state"] == "failed"
    assert said in turn["error"]
    path = f"{ALL}/{reply.json()['conversation_id']}/turns"
    again = dashboard.post(path, json={"message": "Again"}, headers=DANA)
    assert ended(dashboard, again)["answer"] == "Hello again."


def test_an_answer_with_nothing_saved_never_calls_the_model(
    dashboard, models, monkeypatch
):
    hold(dashboard)
    never = says("Never asked.")
    models.extend([says(SIGN), never])
    reply = begin(dashboard)
    turn = ended(dashboard, reply)
    lost = harness.InMemorySaver()
    monkeypatch.setattr(copilot_work, "new_saver", lambda: lost)
    path = f"{ALL}/{reply.json()['conversation_id']}/turns/{turn['turn_id']}/answer"
    answered = dashboard.post(path, json={"confirmed": True}, headers=DANA)
    turn = ended(dashboard, answered)
    assert (turn["state"], never.heard) == ("failed", [])
    assert "no payment left to confirm" in turn["error"]


def test_a_sign_in_our_app_refuses_ends_there(api_client, asked, models):
    refused = asked("start_turn", **TURN)
    assert refused == (200, {"refused": "Your sign-in has expired. Sign in again."})
    assert idle()
    assert models == []


def test_another_handlers_turn_ends_there(api_client, asked, models):
    conversation = begin(api_client).json()
    turn_id = conversation["turns"][0]["turn_id"]
    whose = MARCUS["Authorization"].removeprefix("Bearer ")
    given = {"conversation_id": conversation["conversation_id"], "turn_id": turn_id}
    status, answer = asked("start_turn", **given, sign_in=whose)
    assert (status, "not found" in answer["refused"]) == (200, True)
    assert idle()


def test_a_turn_that_ended_stops_the_work_quietly(dashboard, models, monkeypatch):
    def stopped(self, claim_id):
        raise api.Stopped("Turn 1 has ended")

    monkeypatch.setattr(copilot_work.App, "get_claim", stopped)
    models.append(says(LOOK, "Never."))
    turn = ended(dashboard, begin(dashboard))
    # Our app ended it, so there is nothing to tell it.
    assert (turn["state"], turn["error"]) == ("working", None)


def test_what_a_failure_says_to_the_handler():
    assert copilot_work.why(api.Refused("Error 401: x", 401, "Sign in.")) == "Sign in."
    assert copilot_work.why(copilot.NotPaused("Nothing.")) == "Nothing."
