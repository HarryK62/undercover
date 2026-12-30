import itertools
import threading
import time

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
from backend.tests.making import go_quiet, make_run
from backend.tests.test_configuration import add_version
from backend.tests.tokens import DANA


def work_run(agent, run_id):
    return ask(agent, "work_run", run_id=run_id)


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


def test_a_run_is_worked_to_its_end(api_client, agent, held_dispatch):
    run_id = make_run(agents=5)["run_id"]
    assert work_run(agent, run_id) == (200, {"accepted": True})
    assert latest(api_client)["status"] == "running"
    held_dispatch.set()
    wait_for(ended(api_client))
    assert latest(api_client)["status"] == "finished"


def test_work_that_isnt_there_is_refused(api_client, agent, held_dispatch):
    run_id = make_run()["run_id"]
    api.finish_run(run_id, "stopped")
    assert work_run(agent, run_id) == (200, {"refused": "Run 1 is stopped"})
    assert work_run(agent, 9) == (200, {"refused": "Run 9 not found"})
    for operation, inputs in (
        ("work_round", {}),
        ("carry_round_on", {"proposal_id": 1}),
    ):
        refused = ask(agent, operation, round_id=3, **inputs)
        assert refused == (200, {"refused": "Round 3 not found"})
    assert idle()


def test_a_backend_that_is_down_is_an_error_and_not_a_refusal(agent, monkeypatch):
    def down(_):
        raise httpx.ConnectError("The backend is down")

    monkeypatch.setattr(api, "get_run", down)
    assert work_run(agent, 1)[0] == 500

    def broken(_):
        raise api.Refused("Error 500", 500, "Supabase is down")

    monkeypatch.setattr(api, "get_run", broken)
    assert work_run(agent, 1)[0] == 500
    assert idle()


def test_the_agent_speaks_of_a_run_until_it_ends(
    api_client, agent, held_dispatch, monkeypatch
):
    spoken = []
    monkeypatch.setattr(work, "SPEAK_EVERY", 0.01)
    monkeypatch.setattr(api, "run_heard", spoken.append)
    work_run(agent, make_run()["run_id"])
    wait_for(lambda: len(spoken) > 2)
    held_dispatch.set()
    wait_for(idle)
    assert set(spoken) == {1}


def test_the_agent_stops_speaking_of_a_run_the_app_has_stopped(monkeypatch):
    spoken = []

    def tell():
        spoken.append(1)
        raise api.Stopped("Run 1 has ended")

    monkeypatch.setattr(work, "SPEAK_EVERY", 0.01)
    with work.heard(tell):
        wait_for(lambda: spoken)
        time.sleep(0.1)
    assert spoken == [1]


def test_a_run_the_app_has_stopped_starts_no_more_claims(
    api_client, agent, monkeypatch
):
    """As when a laptop wakes up, and a handler has started something else."""

    class Sleeping(StubModel):
        def _generate(self, messages, *args, **kwargs):
            go_quiet()
            started = api_client.post(
                "/api/dispatches", json={"agents": 1}, headers=DANA
            )
            assert started.status_code == 202, started.text
            return super()._generate(messages, *args, **kwargs)

    never_asked = AIMessage("I'll decide it.")
    llm = Sleeping(messages=iter([never_asked]))
    graph = claim_graph(llm, InMemorySaver())
    monkeypatch.setattr(work, "graphs", lambda *_: lambda: graph)
    monkeypatch.setattr(agent_service, "start", lambda *_, **__: None)
    work_run(agent, make_run(agents=1)["run_id"])
    wait_for(idle)
    first = api.get_run(1)
    assert first["stop_reason"] == "The agent stopped answering."
    statuses = [c["status"] for c in api_client.get("/api/claims").json()]
    assert statuses.count("in_progress") == 1
    assert set(statuses) == {"in_progress", "waiting"}
    # The new one is left alone.
    assert latest(api_client)["run_id"] == 2
    assert latest(api_client)["status"] == "running"


def test_the_ping_is_busy_while_work_is_going(api_client, agent, held_dispatch):
    def status():
        return agent.get("/ping").json()["status"]

    assert status() == "Healthy"
    work_run(agent, make_run()["run_id"])
    assert status() == "HealthyBusy"
    held_dispatch.set()
    wait_for(lambda: status() == "Healthy")
    assert latest(api_client)["status"] == "finished"


def test_a_run_that_breaks_stops_only_itself(api_client, agent, monkeypatch):
    def broken(*_):
        raise KeyError("OPENROUTER_API_KEY")

    monkeypatch.setattr(work, "graphs", broken)
    other = make_run("evaluation", "evaluation", True)["run_id"]
    work_run(agent, make_run()["run_id"])
    wait_for(ended(api_client))
    stopped = latest(api_client)
    assert (stopped["status"], stopped["stop_reason"]) == (
        "stopped",
        "The agent failed (KeyError).",
    )
    assert api.get_run(other)["status"] == "running"


def test_a_run_with_claims_unreached_says_so(api_client, agent, monkeypatch):
    monkeypatch.setattr(work, "graphs", lambda *_: None)
    monkeypatch.setattr(work, "dispatch", lambda *_: False)
    work_run(agent, make_run()["run_id"])
    wait_for(ended(api_client))
    assert latest(api_client)["stop_reason"] == work.UNREACHED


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
    work_run(agent, make_run()["run_id"])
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
    evaluation = ("evaluation", "evaluation", True, 1)
    first = make_run(*evaluation)
    add_version(instructions="The second version.")
    work_run(agent, make_run(*evaluation)["run_id"])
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
