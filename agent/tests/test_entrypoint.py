"""The agent's AgentCore app: its payloads, its key and how it gets ready."""

import os
import random
import subprocess
import sys

import pytest

from agent import api, harness, identity, work
from agent.tests.asking import BEARER, ask, idle, wait_for
from backend.tests.tokens import API_KEY

INPUTS = {
    "start_dispatch": {"agents": 5},
    "start_evaluation": {"agents": 5, "claim_set": "held_out", "tiny": True},
    "start_round": {"handler_id": "HND-01"},
    "decide_proposal": {
        "proposal_id": 4,
        "decision": "rejected",
        "reason": "Too short.",
        "handler_id": "HND-01",
    },
    "resume_claim": {"claim_id": "CLM-1003"},
}


@pytest.fixture
def taken(monkeypatch):
    """What the agent was asked to do, with stand-ins for the work itself."""
    asked = []
    for name in ("start_run", "start_round", "decide_proposal", "resume_claim"):
        monkeypatch.setattr(
            work, name, lambda _, *inputs, name=name: asked.append((name, *inputs))
        )
    return asked


@pytest.fixture
def getting_ready(agent_ready, monkeypatch):
    """The agent before its first request, and what it does to get ready."""
    agent_ready.clear()
    done = []
    monkeypatch.setattr(work, "new_saver", lambda: done.append("pool"))
    monkeypatch.setattr(api, "stop_open_runs", lambda: done.append("stop"))
    return done


@pytest.fixture
def on_runtime(monkeypatch):
    """AgentCore Identity's settings, and a stand-in for what fetches from it."""
    fetched, failures = [], []
    for name in ("OPENROUTER_API_KEY", "UNDERCOVER_API_KEY"):
        monkeypatch.setenv(f"AGENTCORE_CREDENTIAL_{name}_NAME", f"undercover-{name}")
        # So that what the agent sets is undone after the test.
        monkeypatch.setenv(name, "")

    def requires_api_key(*, provider_name):
        def decorate(function):
            def value():
                fetched.append(provider_name)
                if failures:
                    raise failures.pop()
                return function(api_key=f"the value of {provider_name}")

            return value

        return decorate

    monkeypatch.setattr(identity, "requires_api_key", requires_api_key)
    return fetched, failures


def test_importing_the_agent_opens_nothing():
    # In a process of its own, with settings that would fail if they were used.
    look = """
import threading, socket
def refuse(*_): raise AssertionError("opened a connection")
socket.socket.connect = refuse
from runtime.main import app
assert threading.active_count() == 1, threading.enumerate()
from agent import entrypoint, work
assert not entrypoint.ready.is_set() and not work.built
assert work.shared_savers.cache_info().currsize == 0
"""
    env = {**os.environ, "DATABASE_URL": "postgresql://nobody@127.0.0.1:1/none"}
    env.pop(api.KEY, None)
    ran = subprocess.run(  # noqa: S603
        [sys.executable, "-c", look],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr


@pytest.mark.parametrize(("operation", "inputs"), INPUTS.items())
def test_each_operation_is_taken(agent, taken, operation, inputs):
    assert ask(agent, operation, **inputs) == (200, {"accepted": True})
    assert taken == [
        {
            "start_dispatch": ("start_run", None, False, 5),
            "start_evaluation": ("start_run", "held_out", True, 5),
            "start_round": ("start_round", "HND-01"),
            "decide_proposal": (
                "decide_proposal",
                4,
                {
                    "handler_id": "HND-01",
                    "decision": "rejected",
                    "reason": "Too short.",
                },
            ),
            "resume_claim": ("resume_claim", "CLM-1003"),
        }[operation]
    ]


@pytest.mark.parametrize("operation", INPUTS)
@pytest.mark.parametrize("refused", [work.CantTake, harness.CantResume])
def test_each_operation_is_refused(agent, monkeypatch, operation, refused):
    def refuse(*_):
        raise refused("Not now.")

    for name in ("start_run", "start_round", "decide_proposal", "resume_claim"):
        monkeypatch.setattr(work, name, refuse)
    answer = ask(agent, operation, **INPUTS[operation])
    assert answer == (200, {"refused": "Not now."})
    assert idle()


@pytest.mark.parametrize(
    ("payload", "said"),
    [
        ({}, "There is no operation None. The operations are health, start_dispatch"),
        ({"operation": "sign_off"}, "There is no operation 'sign_off'"),
        ({"operation": ["health"]}, "There is no operation ['health']"),
        ({"operation": "start_dispatch"}, "start_dispatch: agents: Field required"),
        ({"operation": "start_dispatch", "agents": 26}, "less than or equal to 25"),
        ({"operation": "start_dispatch", "agents": "5"}, "valid integer"),
        ({"operation": "resume_claim", "claim_id": 3}, "claim_id: Input should be"),
        ({"operation": "health", "deep": True}, "deep: Extra inputs"),
        (["start_dispatch"], "The payload isn't an object"),
        ("start_dispatch", "The payload isn't an object"),
        (3, "The payload isn't an object"),
    ],
)
def test_a_payload_that_is_wrong_gets_a_400(agent, taken, payload, said):
    reply = agent.post("/invocations", json=payload, headers=BEARER)
    assert reply.status_code == 400
    assert said in reply.json()["error"]
    assert taken == []


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong"}, {"Authorization": API_KEY}],
)
def test_off_runtime_a_request_needs_the_key(agent, taken, getting_ready, headers):
    refused = ask(agent, "start_dispatch", headers, agents=5)
    assert refused == (401, {"error": "This needs the agent's key"})
    assert (taken, getting_ready) == ([], [])
    assert ask(agent, "health", headers) == (200, {"healthy": True})


def test_with_no_key_set_nothing_gets_in(agent, taken, monkeypatch):
    monkeypatch.delenv(api.KEY)
    for headers in ({}, {"Authorization": "Bearer "}, BEARER):
        assert ask(agent, "start_dispatch", headers, agents=5)[0] == 401
    assert taken == []


def test_on_runtime_no_key_is_asked_for(agent, taken, on_runtime):
    assert ask(agent, "start_dispatch", {}, agents=5) == (200, {"accepted": True})
    assert len(taken) == 1


def test_the_agent_gets_ready_once_on_its_first_request(agent, taken, getting_ready):
    assert agent.get("/ping").json()["status"] == "Healthy"
    assert getting_ready == []
    assert ask(agent, "health", {}) == (200, {"healthy": True})
    ask(agent, "start_dispatch", agents=5)
    assert getting_ready == ["pool", "stop"]


def test_the_first_request_on_runtime_fetches_each_credential_once(
    agent, taken, getting_ready, on_runtime, monkeypatch
):
    fetched, _ = on_runtime
    monkeypatch.setattr(random, "seed", lambda: getting_ready.append("seed"))
    for _ in range(2):
        assert ask(agent, "start_dispatch", {}, agents=5)[0] == 200
    assert sorted(fetched) == [
        "undercover-OPENROUTER_API_KEY",
        "undercover-UNDERCOVER_API_KEY",
    ]
    assert os.environ["OPENROUTER_API_KEY"] == (
        "the value of undercover-OPENROUTER_API_KEY"
    )
    assert getting_ready == ["seed", "pool", "stop"]


def test_a_failure_to_get_ready_is_tried_again(agent, taken, getting_ready, on_runtime):
    fetched, failures = on_runtime
    failures.append(ValueError("Identity is down"))
    failed = ask(agent, "start_dispatch", {}, agents=5)
    assert failed == (500, {"error": "Identity is down"})
    assert (taken, getting_ready) == ([], [])
    assert os.environ["OPENROUTER_API_KEY"] == ""
    assert ask(agent, "health", {}) == (200, {"healthy": True})
    assert len(fetched) == 3


def test_the_agent_isnt_ready_without_its_key(agent, getting_ready, monkeypatch):
    monkeypatch.delenv(api.KEY)
    status, answer = ask(agent, "health")
    assert status == 500
    assert "UNDERCOVER_API_KEY is missing" in answer["error"]
    assert getting_ready == []


def test_a_pool_that_cant_open_is_closed(monkeypatch):
    closed = []

    class Pool:
        def open(self):
            raise ConnectionError("Supabase is down")

        def close(self):
            closed.append(True)

    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    monkeypatch.setattr(harness, "postgres_pool", lambda _: Pool())
    with pytest.raises(ConnectionError):
        harness.savers()
    assert closed == [True]


def test_the_pool_prepares_no_statements():
    pool = harness.postgres_pool("postgresql://nobody@127.0.0.1:1/none")
    assert isinstance(pool.kwargs, dict)
    assert pool.kwargs["prepare_threshold"] is None


def test_runs_left_running_are_stopped_as_the_agent_gets_ready(
    api_client, agent, agent_ready, monkeypatch
):
    api.create_run("dispatch", None, False, 3)
    agent_ready.clear()
    monkeypatch.setattr(work, "new_saver", lambda: None)
    assert ask(agent, "health")[0] == 200
    assert api_client.get("/api/dispatches/latest").json()["status"] == "stopped"
    wait_for(idle)
