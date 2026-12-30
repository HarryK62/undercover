import itertools
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from agent import api, harness, service
from agent.tests.stubs import StubModel, calls, checker, claim_graph, decision
from backend import agent_service
from backend.tests import tokens
from backend.tests.test_configuration import add_version
from backend.tests.tokens import DANA

# Before the fixture that stops the service getting ready when a test starts it.
get_ready = service.get_ready


def wait_for(done, seconds=10):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "Timed out"
        time.sleep(0.02)


def latest(client):
    return client.get("/api/dispatches/latest").json()


def ended(client):
    return lambda: (
        (latest(client) or {}).get("finished_at") and not service.running.locked()
    )


@pytest.fixture
def agent():
    with TestClient(service.app) as client:
        yield client


@pytest.fixture
def held_dispatch(monkeypatch):
    """A dispatch that works nothing until the test lets it finish."""
    finish = threading.Event()

    def dispatch(graphs, agents, run_id, claims):
        return finish.wait(10)

    monkeypatch.setattr(service, "dispatch", dispatch)
    monkeypatch.setattr(service, "graphs", lambda *_: None)
    yield finish
    finish.set()


def test_a_second_start_is_refused(api_client, agent, held_dispatch):
    assert agent.post("/dispatches", json={"agents": 5}).status_code == 202
    wait_for(lambda: latest(api_client))
    second = agent.post("/dispatches", json={"agents": 5})
    assert second.status_code == 409
    assert "already running" in second.json()["detail"]
    held_dispatch.set()
    wait_for(ended(api_client))
    run = latest(api_client)
    assert (run["run_id"], run["status"], run["agents"]) == (1, "finished", 5)
    assert (run["model"], run["reasoning_effort"]) == ("openai/gpt-6-luna", "low")
    assert agent.post("/dispatches", json={"agents": 1}).status_code == 202
    wait_for(lambda: latest(api_client)["run_id"] == 2)
    wait_for(ended(api_client))


def test_a_dispatch_that_breaks_is_stopped_and_lets_go(api_client, agent, monkeypatch):
    def broken(version):
        raise KeyError("OPENROUTER_API_KEY")

    monkeypatch.setattr(service, "graphs", broken)
    agent.post("/dispatches", json={"agents": 5})
    wait_for(ended(api_client))
    assert latest(api_client)["status"] == "stopped"


def test_a_run_that_cant_be_recorded_lets_go(agent, monkeypatch):
    def down():
        raise httpx.ConnectError("The backend is down")

    monkeypatch.setattr(api, "stop_open_runs", down)
    assert agent.post("/dispatches", json={"agents": 5}).status_code == 202
    wait_for(lambda: not service.running.locked())


def test_a_sign_off_is_paid_during_a_dispatch(
    api_client, agent, held_dispatch, monkeypatch
):
    saver = InMemorySaver()
    llm = calls(decision("approve", 3750), reply="Waiting.")
    graph = claim_graph(llm, saver)
    harness.work_claim("CLM-1003", graph, None)
    monkeypatch.setattr(service, "graphs", lambda *_: lambda: graph)
    monkeypatch.setattr(
        agent_service,
        "resume_claim",
        lambda claim_id: agent.post(f"/claims/{claim_id}/resume"),
    )
    agent.post("/dispatches", json={"agents": 3})
    wait_for(lambda: latest(api_client))
    signed = api_client.post("/api/claims/CLM-1003/sign-off", headers=DANA).json()
    thread = harness.thread("CLM-1003", signed["thread_id"], None)
    assert graph.get_state(thread).next == ()
    assert latest(api_client)["status"] == "running"
    paid = api_client.get("/api/claims/CLM-1003").json()
    assert paid["payment"]["amount"] == 3750.0
    held_dispatch.set()
    wait_for(ended(api_client))


def test_a_service_that_starts_marks_runs_left_running_as_stopped(
    api_client, agent, monkeypatch
):
    api.create_run("dispatch", None, False, 3)
    monkeypatch.setattr(service, "LOOK_AGAIN", 0.01)
    monkeypatch.setattr(service, "graphs", lambda *_: None)
    up = threading.Event()
    real_stop = api.stop_open_runs

    def stop():
        if not up.is_set():
            raise httpx.ConnectError("The backend isn't up yet")
        real_stop()

    monkeypatch.setattr(api, "stop_open_runs", stop)
    service.ready.clear()
    starting = threading.Thread(target=get_ready)
    starting.start()
    early = agent.post("/dispatches", json={"agents": 3})
    assert early.status_code == 409
    assert "still starting" in early.json()["detail"]
    assert latest(api_client)["status"] == "running"
    up.set()
    starting.join(10)
    assert service.ready.is_set()
    assert latest(api_client)["status"] == "stopped"


def test_the_service_wont_start_without_the_key(monkeypatch):
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    with (
        pytest.raises(RuntimeError, match="UNDERCOVER_API_KEY is missing"),
        TestClient(service.app),
    ):
        pass


def test_a_key_the_backend_refuses_is_logged_once(api_client, monkeypatch, caplog):
    monkeypatch.setattr(service, "LOOK_AGAIN", 0)
    monkeypatch.setattr(service, "graphs", lambda *_: None)
    replies = iter([401, 401, 200])

    def stop():
        status = next(replies)
        if status == 401:
            raise api.Refused("Error 401", status)

    monkeypatch.setattr(api, "stop_open_runs", stop)
    get_ready()
    assert caplog.text.count("The backend refused UNDERCOVER_API_KEY") == 1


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

    monkeypatch.setattr(service, "built", {})
    monkeypatch.setattr(service, "model", model)
    monkeypatch.setattr(harness, "CLAIM_MODEL_CALLS", 1)
    service.shared_savers.cache_clear()
    body = {"agents": 1, "claim_set": "evaluation", "tiny": True}
    first = api.create_run("evaluation", "evaluation", True, 1)
    add_version(instructions="The second version.")
    agent.post("/evaluations", json=body)
    wait_for(
        lambda: (
            api_client.get("/api/evaluations").json()[0]["finished_at"]
            and not service.running.locked()
        )
    )
    run = api_client.get("/api/evaluations").json()[0]
    assert (first["version"], run["version"]) == (1, 2)
    assert {text.split("\n\n")[0] for text in asked} == {"The second version."}

    asked.clear()
    harness.work_claim("EV1-CLM-1015", service.graphs(1)(), 1)
    assert asked[0].startswith("You are the UnderCover Agent")
    service.shared_savers.cache_clear()
