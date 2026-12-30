import threading
import time
from typing import Any

import pytest
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langgraph.checkpoint.memory import InMemorySaver

from agent import __main__ as cli
from agent import api, dispatcher, harness
from agent.dispatcher import dispatch
from agent.tests.stubs import calls, checker, claim_graph, decision, timeouts
from backend.tests.making import make_run


def no_graph() -> Any:
    """For a stub that stands in for the harness, and never looks at its graph."""


def declines(failures=()):
    return calls(decision("decline", 0), reply="Declined.", failures=failures)


def swarm(monkeypatch, saver=None, **models):
    """Give each claim run a stub model: the ones listed for that claim in turn, or
    one that declines. Return what compiles the graphs."""
    saver = saver or InMemorySaver()
    real_work = harness.work_claim

    def work(claim_id, _, run_id, resuming):
        queue = models.get(claim_id.replace("-", "_"))
        llm = queue.pop(0) if queue else declines()
        return real_work(claim_id, claim_graph(llm, saver), run_id, resuming)

    monkeypatch.setattr(dispatcher, "work_claim", work)
    return no_graph


def run(graphs, agents=25):
    run_id = make_run("dispatch", None, False, agents)["run_id"]
    return run_id, dispatch(graphs, agents, run_id, [])


def work_some(graphs, *claims, agents=3):
    """Work a few claims outside a run, which is quicker than a whole queue."""
    return dispatch(graphs, agents, run_id=None, claims=list(claims))


def claim(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()


def statuses(client):
    return {c["claim_id"]: c["status"] for c in client.get("/api/claims").json()}


def test_a_dispatch_works_every_claim_oldest_first(api_client, monkeypatch):
    graphs = swarm(monkeypatch)
    run_id, reached = run(graphs)
    assert reached
    assert set(statuses(api_client).values()) == {"decided"}
    submitted = [
        claim(api_client, claim_id)["submitted_on"]
        for claim_id in api.list_run_claims(run_id)
    ]
    assert len(submitted) == 26
    assert submitted == sorted(submitted)


def test_never_more_than_n_claims_at_once(monkeypatch):
    lock = threading.Lock()
    working, most, order = [], [], []

    def slow(claim_id, graph, run_id, resuming):
        with lock:
            working.append(claim_id)
            order.append(claim_id)
            most.append(len(working))
        time.sleep(0.05)
        with lock:
            working.remove(claim_id)
        return harness.Outcome("", "decided")

    monkeypatch.setattr(dispatcher, "work_claim", slow)
    claims = [f"CLM-{i:02}" for i in range(12)]
    assert dispatch(no_graph, agents=4, run_id=None, claims=claims)
    assert max(most) == 4
    assert sorted(order) == claims
    assert set(order[:4]) == set(claims[:4])


@pytest.mark.parametrize("busy", [ModelRateLimitError, ModelTimeoutError])
def test_a_busy_provider_is_waited_for_on_the_same_attempt(
    api_client, monkeypatch, busy
):
    failing = calls(reply="x", failures=[busy("429")])
    threads = []
    real_carry_on = harness.carry_on

    def carry_on(read, graph, run_id):
        threads.append((read["thread_id"], read["attempts"]))
        real_carry_on(read, graph, run_id)

    monkeypatch.setattr(harness, "carry_on", carry_on)
    graphs = swarm(monkeypatch, CLM_1001=[failing, declines()])
    assert work_some(graphs, "CLM-1001", "CLM-1002")
    worked = claim(api_client, "CLM-1001")
    assert (worked["status"], worked["attempts"]) == ("decided", 1)
    assert threads == [(worked["thread_id"], 1)]


def test_a_claim_that_stays_busy_is_left_in_progress(api_client, monkeypatch):
    def always_busy():
        return calls(reply="x", failures=[ModelRateLimitError("429")])

    stuck = [always_busy() for _ in range(dispatcher.TRIES)]
    graphs = swarm(monkeypatch, CLM_1001=stuck)
    assert work_some(graphs, "CLM-1001", "CLM-1002")
    assert stuck == []
    left = claim(api_client, "CLM-1001")
    assert (left["status"], left["attempts"]) == ("in_progress", 1)
    assert claim(api_client, "CLM-1002")["status"] == "decided"
    run_id = make_run("dispatch", None, False, 3)["run_id"]
    assert "CLM-1001" in api.list_run_claims(run_id)
    assert "CLM-1002" not in api.list_run_claims(run_id)


def test_a_failed_claim_is_tried_once_more_in_the_same_dispatch(
    api_client, monkeypatch
):
    failing = [calls(reply="x", failures=timeouts(9)) for _ in range(3)]
    graphs = swarm(monkeypatch, CLM_1001=[failing[0], declines()], CLM_1002=failing[1:])
    assert work_some(graphs, "CLM-1001", "CLM-1002", "CLM-1003")
    recovered = claim(api_client, "CLM-1001")
    assert (recovered["status"], recovered["attempts"]) == ("decided", 2)
    left = claim(api_client, "CLM-1002")
    assert (left["status"], left["attempts"]) == ("needs_handler", 2)
    assert claim(api_client, "CLM-1003")["status"] == "decided"


def test_an_error_outside_a_claim_doesnt_stop_the_others(api_client, monkeypatch):
    graphs = swarm(monkeypatch)
    real_work = dispatcher.work_claim

    def breaks(claim_id, graph, run_id, resuming):
        if claim_id == "CLM-1002":
            raise api.Refused("Error 500: The database is down")
        return real_work(claim_id, graph, run_id, resuming)

    monkeypatch.setattr(dispatcher, "work_claim", breaks)
    names = [f"CLM-100{i}" for i in range(1, 6)]
    assert work_some(graphs, *names)
    decided = [k for k, v in statuses(api_client).items() if v == "decided"]
    assert decided == ["CLM-1001", "CLM-1003", "CLM-1004", "CLM-1005"]


def test_a_run_that_cant_list_its_claims_reached_none(api_client):
    assert dispatch(no_graph, agents=1, run_id=99, claims=[])  # No claims.

    def fails(run_id):
        raise api.Refused("Error 500")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(api, "list_run_claims", fails)
        assert not dispatch(no_graph, agents=1, run_id=1, claims=[])


def test_a_stopped_dispatch_is_carried_on_by_the_next(api_client, monkeypatch):
    saver = InMemorySaver()
    stopping = calls(("get_claim", {}), decision("decline", 0), reply="Declined.")
    stopping.stop_at = 2
    graphs = swarm(monkeypatch, saver, CLM_1005=[stopping])
    with pytest.raises(KeyboardInterrupt):
        work_some(graphs, "CLM-1004", "CLM-1005", "CLM-1006")
    stopped = claim(api_client, "CLM-1005")
    assert (stopped["status"], stopped["attempts"]) == ("in_progress", 1)

    # The stub is used up, so the claim's next model only declines.
    _, reached = run(graphs)
    assert reached
    finished = claim(api_client, "CLM-1005")
    assert (finished["status"], finished["attempts"]) == ("decided", 1)
    assert finished["thread_id"] == stopped["thread_id"]
    steps = api_client.get("/api/claims/CLM-1005/steps").json()
    assert sum("get_claim(" in s["content"] for s in steps) == 1
    assert set(statuses(api_client).values()) == {"decided"}


def test_a_claim_in_hand_is_skipped(api_client, monkeypatch):
    graphs = swarm(monkeypatch)
    with harness.in_hand.hold("CLM-1003", wait=False):
        assert work_some(graphs, "CLM-1002", "CLM-1003")
    assert statuses(api_client)["CLM-1003"] == "waiting"
    assert harness.in_hand.claims == set()


def test_cost_and_time_are_recorded_with_the_run(api_client, monkeypatch):
    dear = calls(decision("decline", 0), reply="Declined.", cost=0.02)
    failing = calls(reply="All done.", cost=0.01)
    graphs = swarm(monkeypatch, CLM_1001=[failing, dear])
    run_id, _ = run(graphs)
    latest = api_client.get("/api/dispatches/latest").json()
    assert latest["run_id"] == run_id
    assert latest["cost"] == pytest.approx(0.05)
    worked = {c["claim_id"]: c for c in latest["claims"]}
    assert worked["CLM-1001"]["cost"] == pytest.approx(0.05)
    assert worked["CLM-1001"]["seconds"] > 0
    assert worked["CLM-1002"]["cost"] == 0


def test_cli_works_the_claims_named(api_client, monkeypatch):
    claim_llm = calls(
        decision("decline", 0), "Declined.", decision("decline", 0), reply="Declined."
    )
    check = api.get_check_setup()
    monkeypatch.setattr(
        cli, "model", lambda used: checker() if used == check else claim_llm
    )
    cli.main(["CLM-1005", "CLM-1006"])
    worked = statuses(api_client)
    assert [k for k, v in worked.items() if v == "decided"] == ["CLM-1005", "CLM-1006"]
    assert api_client.get("/api/dispatches/latest").json() is None


def test_cli_needs_a_claim(capsys):
    with pytest.raises(SystemExit):
        cli.main([])
    assert "claim_ids" in capsys.readouterr().err
