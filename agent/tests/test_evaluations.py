import inspect
import re

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from agent import api, direct, harness, service, tools
from agent.dispatcher import dispatch
from agent.tests.stubs import calls, claim_graph, decision
from agent.tests.test_service_runs import wait_for


def evaluation(client, run_id=1):
    return client.get(f"/api/evaluations/{run_id}").json()


def ended(client):
    def look():
        shown = client.get("/api/evaluations").json()
        over = shown and shown[0]["finished_at"]
        return over and not service.running.locked()

    return look


def answers(saver, *models):
    """Give each claim run the next stub model in turn."""
    queue = list(models)
    return lambda: claim_graph(queue.pop(0), saver)


def saved(saver):
    return list(saver.list(None))


def test_an_evaluation_from_start_to_scoreboard(api_client, monkeypatch):
    before = api_client.get("/api/claims").json()
    saver = InMemorySaver()
    # In the order the claims were submitted, one at a time.
    graphs = answers(
        saver,
        calls(decision("approve", 2000), reply="Waiting.", cost=0.001),
        calls(decision("approve", 785), reply="Approved.", cost=0.001),
        calls(decision("approve", 51), reply="Approved.", cost=0.001),
        calls(decision("decline", 0), reply="Declined.", cost=0.001),
        calls(decision("refer", 0), reply="Referred.", cost=0.001),
    )
    monkeypatch.setattr(service, "graphs", lambda *_: graphs)
    with TestClient(service.app) as agent:
        body = {"agents": 1, "claim_set": "evaluation", "tiny": True}
        assert agent.post("/evaluations", json=body).status_code == 202
        wait_for(ended(api_client))
    shown = evaluation(api_client)
    assert (shown["status"], shown["claim_set"], shown["tiny"]) == (
        "finished",
        "evaluation",
        True,
    )
    assert [c["mistake_cost"] for c in shown["claims"]] == [2000, 40, 1, 1500, 50]
    assert shown["scores"]["accuracy"] == 0.2
    assert shown["scores"]["cost_per_claim"] == pytest.approx(0.002)
    assert shown["scores"]["seconds_per_claim"] > 0
    # The first is over the limit: held, which finishes a copy, so its saved
    # progress is gone, as is every other copy's.
    held = api_client.get("/api/claims/EV1-CLM-1015").json()
    assert (held["status"], held["payment"]) == ("awaiting_signoff", None)
    assert saved(saver) == []
    assert api_client.get("/api/claims").json() == before
    # A dispatch afterwards works the queue and no copies.
    run_id = api.create_run("dispatch", None, False, 3)["run_id"]
    queue = api.list_run_claims(run_id)
    assert len(queue) == 26
    assert not any(claim.startswith("EV") for claim in queue)


def ended_with(graph):
    """What a graph's work ends with, which names an interrupt if it paused."""
    ends = []
    invoke = graph.invoke

    def watched(*args, **kwargs):
        ends.append(invoke(*args, **kwargs))
        return ends[-1]

    graph.invoke = watched
    return ends


@pytest.mark.parametrize("claim_id", ["EV1-CLM-1015", "CLM-1003"])
def test_only_a_copy_over_the_limit_ends_without_a_pause(api_client, claim_id):
    api.create_run("evaluation", "evaluation", True, 1)
    llm = calls(decision("approve", 2000), reply="Waiting.")
    saver = InMemorySaver()
    graph = claim_graph(llm, saver)
    ends = ended_with(graph)
    outcome = harness.work_claim(claim_id, graph, None)
    assert outcome.line == f"{claim_id}: approve $2,000.00 (awaiting_signoff)"
    copy = claim_id.startswith("EV")
    assert ("__interrupt__" in ends[0]) is not copy
    assert bool(saved(saver)) is not copy


def test_a_copy_whose_payment_is_refused_ends_without_a_pause(api_client, on_gateway):
    api.create_run("evaluation", "evaluation", True, 1)
    on_gateway.forbidden = {"undercover-app___pay_claim"}
    saver = InMemorySaver()
    graph = claim_graph(calls(decision("approve", 300), reply="Approved."), saver)
    ends = ended_with(graph)
    outcome = harness.work_claim("EV1-CLM-1015", graph, 1)
    assert outcome.status == "awaiting_signoff"
    assert "__interrupt__" not in ends[0]
    assert saved(saver) == []


def test_a_claim_in_the_queue_keeps_its_saved_progress(api_client):
    saver = InMemorySaver()
    llm = calls(decision("approve", 3750), reply="Waiting.")
    harness.work_claim("CLM-1003", claim_graph(llm, saver), None)
    assert saved(saver)


def test_a_failed_copy_is_tried_again_and_leaves_nothing_saved(api_client):
    saver = InMemorySaver()
    broken = [ValueError("Broken")] * 3
    graphs = answers(
        saver,
        calls(reply="", failures=list(broken)),
        calls(reply="", failures=list(broken)),
        *(calls(decision("decline", 0), reply="Declined.") for _ in range(4)),
    )
    run_id = api.create_run("evaluation", "evaluation", True, 1)["run_id"]
    assert dispatch(graphs, 1, run_id, [])
    api.finish_run(run_id, "finished")
    first = evaluation(api_client)["claims"][0]
    assert (first["status"], first["decision"]) == ("needs_handler", None)
    # Undecided, so it counts as a referral of a claim the handler declined.
    assert (first["right"], first["mistake_cost"]) == (False, 50)
    assert saved(saver) == []


def test_an_evaluation_stopped_partway_shows_as_stopped(api_client):
    stopping = calls(("get_claim", {}), reply="x")
    stopping.stop_at = 2
    declines = [calls(decision("decline", 0), reply="Declined.") for _ in range(4)]
    run_id = api.create_run("evaluation", "held_out", True, 1)["run_id"]
    with pytest.raises(KeyboardInterrupt):
        dispatch(answers(InMemorySaver(), stopping, *declines), 1, run_id, [])
    # As the agent's service does when it starts again.
    api.stop_open_runs()
    shown = evaluation(api_client)
    assert shown["status"] == "stopped"
    left = [c["claim_id"] for c in shown["claims"] if c["status"] == "in_progress"]
    assert len(left) == 1
    run_id = api.create_run("dispatch", None, False, 3)["run_id"]
    assert left[0] not in api.list_run_claims(run_id)


def test_the_agent_isnt_told_it_has_a_copy(api_client):
    saver = InMemorySaver()
    llm = calls(("get_claim", {}), decision("decline", 0), reply="Declined.")
    api.create_run("evaluation", "evaluation", True, 1)
    harness.work_claim("EV1-CLM-1015", claim_graph(llm, saver), 1)
    assert "EV1-CLM-1015" in llm.seen[1]
    assert "evaluation" not in llm.seen[1]


def test_the_agent_cant_read_the_scoreboard():
    functions = dict(inspect.getmembers(api, inspect.isfunction))
    asked = " ".join(functions) + " ".join(
        t.name for t in tools.claim_tools(direct, 1, remembers=False)
    )
    hidden = "evaluation|score|answer|handler|start_dispatch|versions|recipe|setting"
    assert not re.search(hidden, asked)
    source = inspect.getsource(api)
    assert not re.search("/evaluations|/dispatches|/settings|/recipes", source)
