import itertools
import threading

import httpx
import pytest
from bedrock_agentcore import BedrockAgentCoreApp
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from agent import api, harness, work
from agent.tests.asking import ask, idle, wait_for
from agent.tests.stubs import StubModel, calls, checker, claim_graph, decision
from backend import agent_service
from backend.tests import tokens
from backend.tests.test_configuration import add_version
from backend.tests.tokens import DANA


def latest(client):
    return client.get("/api/dispatches/latest").json()


def ended(client):
    return lambda: (latest(client) or {}).get("finished_at") and idle()


@pytest.fixture
def held_dispatch(monkeypatch):
    """A dispatch that works nothing until the test lets it finish."""
    finish = threading.Event()

    def dispatch(graphs, agents, run_id, claims):
        return finish.wait(10)

    monkeypatch.setattr(work, "dispatch", dispatch)
    monkeypatch.setattr(work, "graphs", lambda *_: None)
    yield finish
    finish.set()
    wait_for(idle)


def test_a_second_start_is_refused(api_client, agent, held_dispatch):
    assert ask(agent, "start_dispatch", agents=5) == (200, {"accepted": True})
    wait_for(lambda: latest(api_client))
    second = ask(agent, "start_dispatch", agents=5)
    assert second == (
        200,
        {"refused": "A dispatch is already running. Try again when it has finished."},
    )
    held_dispatch.set()
    wait_for(ended(api_client))
    run = latest(api_client)
    assert (run["run_id"], run["status"], run["agents"]) == (1, "finished", 5)
    assert (run["model"], run["reasoning_effort"]) == ("openai/gpt-6-luna", "low")
    assert ask(agent, "start_dispatch", agents=1)[1] == {"accepted": True}
    wait_for(lambda: latest(api_client)["run_id"] == 2)
    wait_for(ended(api_client))


def test_the_ping_is_busy_while_work_is_going(api_client, agent, held_dispatch):
    def status():
        return agent.get("/ping").json()["status"]

    assert status() == "Healthy"
    ask(agent, "start_dispatch", agents=5)
    assert status() == "HealthyBusy"
    held_dispatch.set()
    wait_for(lambda: status() == "Healthy")
    assert latest(api_client)["status"] == "finished"


def test_a_dispatch_that_breaks_is_stopped_and_lets_go(api_client, agent, monkeypatch):
    def broken(*_):
        raise KeyError("OPENROUTER_API_KEY")

    monkeypatch.setattr(work, "graphs", broken)
    ask(agent, "start_dispatch", agents=5)
    wait_for(ended(api_client))
    assert latest(api_client)["status"] == "stopped"


def test_a_run_that_cant_be_recorded_lets_go(agent, monkeypatch, caplog):
    def down():
        raise httpx.ConnectError("The backend is down")

    monkeypatch.setattr(api, "stop_open_runs", down)
    assert ask(agent, "start_dispatch", agents=5)[0] == 200
    wait_for(idle)
    assert "A dispatch failed" in caplog.text
    assert ask(agent, "start_dispatch", agents=5)[1] == {"accepted": True}
    wait_for(idle)


def test_a_thread_that_cant_start_leaves_nothing_registered(monkeypatch):
    app = BedrockAgentCoreApp()

    def start(_):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", start)
    with pytest.raises(RuntimeError):
        work.in_background(app, "A dispatch", lambda: None)
    assert app.get_current_ping_status() == "Healthy"


def test_a_sign_off_is_paid_during_a_dispatch(
    api_client, agent, held_dispatch, monkeypatch
):
    saver = InMemorySaver()
    llm = calls(decision("approve", 3750), reply="Waiting.")
    graph = claim_graph(llm, saver)
    harness.work_claim("CLM-1003", graph, None)
    monkeypatch.setattr(work, "graphs", lambda *_: lambda: graph)
    monkeypatch.setattr(
        agent_service,
        "resume_claim",
        lambda claim_id: ask(agent, "resume_claim", claim_id=claim_id),
    )
    ask(agent, "start_dispatch", agents=3)
    wait_for(lambda: latest(api_client))
    signed = api_client.post("/api/claims/CLM-1003/sign-off", headers=DANA).json()
    thread = harness.thread("CLM-1003", signed["thread_id"], None)
    wait_for(lambda: graph.get_state(thread).next == ())
    assert latest(api_client)["status"] == "running"
    paid = api_client.get("/api/claims/CLM-1003").json()
    assert paid["payment"]["amount"] == 3750.0
    held_dispatch.set()
    wait_for(ended(api_client))


def test_a_key_set_after_the_modules_load_is_sent(api_client, monkeypatch):
    """The command line loads `.env` after it imports the agent's modules."""
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    with pytest.raises(api.Refused) as refused:
        api.get_claim("CLM-1001")
    assert refused.value.status == 401
    monkeypatch.setenv("UNDERCOVER_API_KEY", tokens.API_KEY)
    assert api.get_claim("CLM-1001")["claim_id"] == "CLM-1001"


def test_a_run_uses_the_version_it_recorded(api_client, agent, monkeypatch):
    """A second version, once kept, gives the next run its instructions and model."""
    asked = []

    class Listening(StubModel):
        def _generate(self, messages, *args, **kwargs):
            asked.append(messages[0].text)
            return super()._generate(messages, *args, **kwargs)

    def model(used):
        if used == api.get_check_setup():
            return checker()
        message = AIMessage(content="No decision.")
        return Listening(messages=itertools.repeat(message))

    monkeypatch.setattr(work, "built", {})
    monkeypatch.setattr(work, "model", model)
    monkeypatch.setattr(harness, "CLAIM_MODEL_CALLS", 1)
    work.shared_savers.cache_clear()
    body = {"agents": 1, "claim_set": "evaluation", "tiny": True}
    first = api.create_run("evaluation", "evaluation", True, 1)
    add_version(instructions="The second version.")
    ask(agent, "start_evaluation", **body)
    wait_for(
        lambda: api_client.get("/api/evaluations").json()[0]["finished_at"] and idle()
    )
    run = api_client.get("/api/evaluations").json()[0]
    assert (first["version"], run["version"]) == (1, 2)
    assert {text.split("\n\n")[0] for text in asked} == {"The second version."}

    asked.clear()
    harness.work_claim("EV1-CLM-1015", work.graphs(1)(), 1)
    assert asked[0].startswith("You are the UnderCover Agent")
    work.shared_savers.cache_clear()
