import inspect
import itertools
import threading
import time
from functools import cache
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver

from agent import api, harness, improver, improver_api, service
from agent.tests.stubs import StubModel, calls, claim_graph
from agent.tests.test_service_runs import wait_for
from backend import agent_service
from backend.tests.evaluations import work
from backend.tests.test_configuration import LUNA
from backend.tests.tokens import DANA

COST = 0.01
RESULTS = ("read_results", {})
EVALUATE = ("run_evaluation", {})
RECIPE = ("propose_recipe", {"recipe": "1. Look first.", "reason": "It guessed."})


def change(**changes):
    args = {"instructions": "Decide with care.", **LUNA, "reason": "Too generous."}
    return ("propose_change", args | changes)


class Desk:
    """A handler at the dashboard, the agent's service, and an improver that follows a
    script. An evaluation's claims are written straight to the records."""

    def __init__(self, client: TestClient, monkeypatch) -> None:
        self.client = client
        self.patch = monkeypatch
        self.llm = calls(reply="Done.")
        self.options = {}
        self.saver = InMemorySaver()
        # How many claims each evaluation gets wrong, in turn, and then none.
        self.wrong = [5, 5, 5]
        monkeypatch.setattr(improver, "model", self.model)
        monkeypatch.setattr(service, "dispatch", self.dispatch)
        monkeypatch.setattr(service, "graphs", lambda version=None: lambda: None)
        monkeypatch.setattr(service, "shared_savers", lambda: lambda: self.saver)

    def model(self, configuration, **options):
        self.options = configuration | options
        return self.llm

    def dispatch(self, graphs, agents, run_id, claims):
        work(run_id, wrong=self.wrong.pop(0) if self.wrong else 0)
        return True

    def script(self, *turns):
        self.llm = calls(*turns, reply="Done.", cost=COST)

    def act(self, path, body=None):
        return self.client.post(f"/api{path}", json=body, headers=DANA)

    def round(self, round_id=1):
        return self.client.get(f"/api/rounds/{round_id}").json()

    def idle(self):
        wait_for(lambda: not service.running.locked())

    def start(self):
        reply = self.act("/rounds")
        assert reply.status_code == 202, reply.text
        self.idle()

    def approve(self, proposal_id):
        reply = self.act(f"/proposals/{proposal_id}/approve")
        self.idle()
        return reply

    def reject(self, proposal_id, reason):
        self.act(f"/proposals/{proposal_id}/reject", {"reason": reason})
        self.idle()


@pytest.fixture
def agent():
    with TestClient(service.app) as client:
        yield client


@pytest.fixture
def desk(api_client, agent, monkeypatch):
    def post(url, json, timeout):
        return agent.post(url.removeprefix("http://127.0.0.1:8002"), json=json)

    monkeypatch.setattr(agent_service.httpx, "post", post)
    return Desk(api_client, monkeypatch)


def test_a_full_round(desk):
    desk.script(RESULTS, change(), change(reason="Again."), EVALUATE, RECIPE)
    desk.start()
    waiting = desk.round()
    assert waiting["stage"] == "change_waiting"
    assert len(desk.client.get("/api/evaluations").json()) == 3
    assert desk.client.get("/api/configuration/current").json()["version"] == 1
    # It read the results: the mistakes, and no held-out claim.
    assert '"wrong"' in desk.llm.seen[1]
    assert "CLM-11" not in desk.llm.seen[1]

    desk.reject(1, "Say what to check.")
    assert "Say what to check." in desk.llm.seen[2]
    assert desk.round()["stage"] == "change_waiting"
    desk.approve(2)
    waiting = desk.round()
    assert (waiting["stage"], waiting["verdict"]) == ("recipe_waiting", "kept")
    assert "Saved as version 2" in desk.llm.seen[3]
    assert '"kept": true' in desk.llm.seen[4]
    assert desk.client.get("/api/configuration/current").json()["version"] == 2

    desk.approve(3)
    done = desk.round()
    assert "Saved as recipe version 2" in desk.llm.seen[5]
    assert (done["stage"], done["note"]) == ("finished", None)
    assert (done["version"], done["reason"]) == (2, "Again.")
    assert done["before"]["accuracy"] == pytest.approx(0.8)
    assert done["after"]["accuracy"] == 1
    # Six calls of its own, each counted once, whatever paused it in between.
    evaluations = 6 * 25 * (0.001 + 0.00004)
    assert done["cost"] == pytest.approx(evaluations + 6 * COST)
    assert list(desk.saver.list(None)) == []
    assert desk.options["reasoning_effort"] == "medium"
    assert desk.options["model_kwargs"] == {"parallel_tool_calls": False}


@pytest.mark.parametrize(
    ("changes", "told"),
    [
        ({"model": "openai/gpt-9"}, "isn't allowed"),
        ({"reasoning_effort": "high"}, "isn't allowed"),
        ({"instructions": "Decline CLM-1015."}, "name a claim"),
        ({"reason": " "}, "Give the reason too."),
    ],
)
def test_a_proposal_that_isnt_allowed_goes_back(desk, changes, told):
    desk.script(change(**changes), change())
    desk.start()
    assert told in desk.llm.seen[1]
    (proposal,) = desk.round()["proposals"]
    assert proposal["reason"] == "Too generous."


def test_one_change_and_one_recipe_a_round(desk):
    desk.script(change(), EVALUATE, change(), RECIPE, RECIPE)
    desk.start()
    desk.approve(1)
    assert "already tested a change" in desk.llm.seen[3]
    desk.approve(2)
    assert "already saved a new recipe" in desk.llm.seen[5]
    assert len(desk.round()["proposals"]) == 2
    assert desk.round()["stage"] == "finished"


def test_an_evaluation_with_nothing_to_evaluate_is_refused(desk):
    desk.script(EVALUATE)
    desk.start()
    assert "Propose a change first" in desk.llm.seen[1]
    assert "no change" in desk.round()["note"]


def test_an_approval_during_a_dispatch_is_refused(desk):
    desk.script(change(), EVALUATE)
    desk.start()
    finish = threading.Event()
    desk.patch.setattr(service, "dispatch", lambda *_: finish.wait(10))
    assert desk.act("/dispatches", {"agents": 5}).status_code == 202
    for path in ("/proposals/1/approve", "/rounds"):
        refused = desk.act(path)
        assert refused.status_code == 409
        assert refused.json()["detail"].startswith("A dispatch is already running")
    assert desk.round()["proposals"][0]["decision"] is None
    finish.set()
    desk.idle()
    desk.patch.setattr(service, "dispatch", desk.dispatch)
    assert desk.approve(1).status_code == 202
    assert desk.round()["verdict"] == "kept"
    # An earlier proposal can't be decided again, and the refusal lets go.
    assert desk.act("/proposals/1/approve").status_code == 409
    assert not service.running.locked()


def test_the_improvers_work_is_named_when_something_else_is_refused(desk):
    finish = threading.Event()
    desk.patch.setattr(service, "dispatch", lambda *_: finish.wait(10))
    desk.act("/rounds")
    refused = desk.act("/dispatches", {"agents": 5})
    assert "The improver's work on a round is already" in refused.json()["detail"]
    desk.act("/rounds/1/stop")
    finish.set()
    desk.idle()


def test_a_waiting_round_survives_a_restart(desk):
    desk.script(change(), EVALUATE)
    desk.start()
    # The next process, on the same saved progress.
    api.stop_open_runs()
    desk.approve(1)
    assert (desk.round()["stage"], desk.round()["verdict"]) == ("finished", "kept")


def test_lost_progress_stops_the_round(desk):
    desk.script(change(), EVALUATE)
    desk.start()
    desk.saver = InMemorySaver()
    desk.approve(1)
    done = desk.round()
    assert (done["stage"], done["note"]) == ("stopped", improver.LOST)
    assert done["verdict"] == "stopped"


def test_the_cap_on_calls_holds_across_approvals(desk):
    desk.patch.setattr(improver, "ROUND_MODEL_CALLS", 3)
    desk.script(change(), change(), RESULTS, RESULTS, RESULTS)
    desk.start()
    desk.reject(1, "No.")
    desk.approve(2)
    assert len(desk.llm.seen) == 3
    assert (desk.round()["stage"], desk.round()["why"]) == (
        "finished",
        "It was never evaluated.",
    )


def test_the_improver_stops_when_the_limit_is_spent(desk):
    desk.script(RESULTS, RESULTS, RESULTS)
    for message in (messages := list(desk.llm.messages)):
        message.response_metadata["token_usage"]["cost"] = 0.3
    desk.llm = StubModel(messages=iter(messages))
    desk.start()
    assert len(desk.llm.seen) == 2
    assert desk.round()["note"] == "The round spent its limit."


def test_an_improver_that_fails_stops_the_round(desk):
    desk.llm = calls(reply="", failures=[ValueError("Broken")])
    desk.start()
    assert desk.round()["note"] == "The improver failed (ValueError)."
    assert not service.running.locked()


def test_a_round_that_cant_open_its_checkpointer_is_stopped(desk):
    def down():
        raise ConnectionError("Supabase is down")

    desk.patch.setattr(service, "shared_savers", down)
    desk.start()
    assert desk.round()["note"] == "The improver failed (ConnectionError)."
    assert not service.running.locked()


def test_the_checkpointer_is_set_up_once_when_two_threads_need_it(desk, monkeypatch):
    opened = []

    def savers():
        opened.append(1)
        time.sleep(0.2)
        return lambda: desk.saver

    monkeypatch.setattr(service, "savers", savers)
    monkeypatch.setattr(service, "shared_savers", cache(savers))
    monkeypatch.setattr(service, "built", {})
    monkeypatch.setattr(service, "graphs", real_graphs)
    monkeypatch.setattr(service, "claim_graphs", lambda *_: lambda: None)
    monkeypatch.setattr(service, "model", lambda _: None)
    starting = threading.Thread(target=service.graphs)
    starting.start()
    service.new_saver()
    starting.join()
    assert len(opened) == 1


def test_a_first_evaluation_cut_short_stops_the_round(desk):
    desk.patch.setattr(service, "dispatch", lambda *_: False)
    desk.start()
    assert "cut short" in desk.round()["note"]
    # The other two never started.
    assert len(desk.client.get("/api/evaluations").json()) == 1
    assert desk.llm.seen == []


def test_a_round_stopped_as_it_works_starts_no_more_claims(desk, monkeypatch):
    """The real dispatcher, with a handler stopping the round during the first claim."""
    asked = []
    real_call = api.call

    def call(method, path, body=None):
        asked.append(path)
        return real_call(method, path, body)

    monkeypatch.setattr(api, "call", call)

    class Stopping(StubModel):
        def _generate(self, messages, *args, **kwargs):
            desk.act("/rounds/1/stop")
            return super()._generate(messages, *args, **kwargs)

    llm = Stopping(messages=itertools.repeat(AIMessage("I'll decide it.")))
    graph = claim_graph(llm, InMemorySaver())
    monkeypatch.setattr(service, "graphs", lambda version=None: lambda: graph)
    monkeypatch.setattr(service, "dispatch", harness_dispatch)
    desk.start()
    assert desk.round()["stage"] == "stopped"
    (run,) = desk.client.get("/api/evaluations").json()
    assert run["status"] == "stopped"
    starts = [path for path in asked if path.endswith("/start")]
    assert len(starts) == len(set(starts))
    assert not any(path.endswith("/release") for path in asked)
    assert desk.round()["cost"] == 0


harness_dispatch = service.dispatch
real_graphs = service.graphs


def test_the_improver_has_four_tools_and_no_way_round_our_rules():
    work_in_hand = {"round_id": 1, "left": 1, "models": [], "version": None}
    hand = improver.RoundInHand(work_in_hand, lambda work, claim_set: True)
    assert [tool.name for tool in hand.tools()] == [
        "read_results",
        "propose_change",
        "run_evaluation",
        "propose_recipe",
    ]
    source = inspect.getsource(improver_api)
    for path in ("/settings", "/evaluations/", "/configuration", "/grades", "/judge"):
        assert path not in source
    assert "PUT" not in source


def test_a_rounds_traces(desk, monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setattr(harness, "CallbackHandler", lambda: None)
    traced: dict = dict(improver.trace("Improver round 1", "round-1-abc", ["round-1"]))
    assert traced["run_name"] == "Improver round 1"
    assert traced["metadata"]["langfuse_session_id"] == "round-1-abc"
    assert traced["metadata"]["langfuse_tags"] == ["round-1"]
    # A claim in a round's evaluation: the round's tag from its graph, and the
    # claim's and the run's from its own config.
    seen = []

    def look(_, config):
        seen.append(config["tags"])

    def new_graph() -> Any:
        return RunnableLambda(look)

    graph: Any = service.tagged(new_graph, "round-1")()
    graph.invoke("x")
    assert seen == [["round-1"]]
    claims: dict = dict(harness.traced("EV4-CLM-1001", "session", 4))
    assert claims["metadata"]["langfuse_tags"] == ["EV4-CLM-1001", "run-4"]
