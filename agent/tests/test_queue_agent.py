import logging

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from agent import __main__ as cli
from agent import api, harness
from agent.tests.stubs import StubModel, calls, decision, timeouts
from agent.tools import RunContext


def work(claim_id):
    return ("work_claim", {"claim_id": claim_id})


def todos(*items):
    return (
        "write_todos",
        {"todos": [{"content": c, "status": s} for c, s in items]},
    )


def declines():
    return calls(decision("decline", 0), reply="Declined.")


def failing():
    return calls(reply="x", failures=timeouts(9))


def run_with(cap, llm, **claim_models):
    """Run the queue agent with a fresh stub claim model for each claim it works:
    the ones given for that claim in turn, or one that declines."""

    def work_one(claim_id):
        models = claim_models.get(claim_id.replace("-", "_"))
        claim_llm = models.pop(0) if models else declines()
        graph = harness.claim_graph(claim_llm, InMemorySaver())
        return harness.work_claim(claim_id, graph, None)

    run = RunContext(api.start_run(cap)["run_id"], cap, work_one)
    return run, harness.work_queue(run, harness.queue_agent(llm, InMemorySaver()))


def status(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()["status"]


def test_a_run_plans_works_and_summarizes(api_client, caplog):
    caplog.set_level(logging.INFO, logger="agent")
    plan = [("Work CLM-1001", "pending"), ("Work CLM-1002", "pending")]
    done = [("Work CLM-1001", "completed"), ("Work CLM-1002", "completed")]
    llm = calls(
        ("list_waiting_claims", {}),
        todos(*plan),
        work("CLM-1001"),
        work("CLM-1002"),
        work("CLM-1003"),
        todos(*done),
        reply="Worked three claims: three declined.",
    )
    claim_llm = calls(
        decision("decline", 0),
        "Declined.",
        decision("decline", 0),
        "Declined.",
        decision("decline", 0),
        reply="Declined.",
    )
    summary = harness.run_queue(3, llm, claim_llm, InMemorySaver())
    assert summary == "Worked three claims: three declined."
    latest = api_client.get("/api/runs/latest").json()
    assert latest["cap"] == 3
    assert latest["summary"] == summary
    assert latest["todos"] == [{"content": c, "status": s} for c, s in done]
    assert caplog.messages == [
        *[f"CLM-100{i}: decline $0.00 (decided)" for i in (1, 2, 3)],
        summary,
    ]
    assert [status(api_client, f"CLM-100{i}") for i in (1, 2, 3, 4)] == [
        "decided",
        "decided",
        "decided",
        "waiting",
    ]


def test_the_waiting_list_shows_the_cap(api_client, monkeypatch):
    monkeypatch.setattr(harness, "MAX_NUDGES", 0)
    llm = calls(("list_waiting_claims", {}), reply="Done.")
    run_with(5, llm)
    lines = llm.seen[1].splitlines()
    assert len(lines) == 26
    assert lines[-1] == "You may work 5 more claims in this run."
    assert "CLM-1001 | trip_delay | $420.00" in llm.seen[1]


def test_an_uncapped_run_has_every_waiting_claim_to_work(api_client):
    llm = calls(("list_waiting_claims", {}), reply="Done.")
    llm_run = RunContext(api.start_run(0)["run_id"], 0, lambda _: "")
    harness.queue_agent(llm, InMemorySaver()).invoke(
        harness.ask("Go."), {"configurable": {"thread_id": "t"}}, context=llm_run
    )
    assert llm.seen[1].endswith("This run has no cap.")
    assert len(harness.missed(llm_run)) == 25


def test_the_cap_is_kept(api_client):
    llm = calls(work("CLM-1001"), work("CLM-1002"), work("CLM-1003"), reply="Done.")
    run_with(2, llm)
    assert llm.seen[3] == (
        "The cap of 2 claims for this run is reached. Leave CLM-1003 waiting."
    )
    assert status(api_client, "CLM-1003") == "waiting"


def test_the_cap_holds_when_claims_are_handed_over_at_once(api_client):
    at_once = AIMessage(
        content="",
        tool_calls=[
            {"name": "work_claim", "args": {"claim_id": c}, "id": c}
            for c in ("CLM-1001", "CLM-1002")
        ],
    )
    llm = StubModel(messages=iter([at_once, AIMessage(content="Done.")]))
    run_with(1, llm)
    assert status(api_client, "CLM-1001") == "decided"
    assert status(api_client, "CLM-1002") == "waiting"


def test_a_failing_claim_does_not_stop_the_run(api_client):
    llm = calls(
        work("CLM-1001"),
        work("CLM-1002"),
        work("CLM-1003"),
        work("CLM-1002"),
        reply="Done; CLM-1002 is left for a handler.",
    )
    run_with(3, llm, CLM_1002=[failing(), failing()])
    reports = llm.seen[1:5]
    assert reports[1].endswith("back in the queue")
    assert reports[2] == "CLM-1003: decline $0.00 (decided)"
    assert reports[3].endswith("left for a handler")
    assert status(api_client, "CLM-1002") == "needs_handler"


def test_missed_claims_send_the_agent_back(api_client):
    llm = calls(work("CLM-1001"), "Done too early.", work("CLM-1002"), reply="Done.")
    _, summary = run_with(2, llm)
    assert summary == "Done."
    nudge = next(m for m in llm.seen if m.startswith("Before you finish"))
    assert "CLM-1002" in nudge
    assert "CLM-1003" not in nudge
    assert status(api_client, "CLM-1002") == "decided"
    assert status(api_client, "CLM-1003") == "waiting"


def test_the_agent_is_not_sent_back_for_ever(api_client, monkeypatch):
    monkeypatch.setattr(harness, "MAX_NUDGES", 2)
    _, summary = run_with(1, calls("First.", "Second.", reply="Third."))
    assert summary == "Third."
    assert status(api_client, "CLM-1001") == "waiting"


def test_the_cap_counts_claims_not_attempts(api_client):
    llm = calls(
        work("CLM-1001"),
        work("CLM-1002"),
        work("CLM-1001"),
        work("CLM-1003"),
        reply="Done.",
    )
    run_with(2, llm, CLM_1001=[failing(), declines()])
    assert status(api_client, "CLM-1001") == "decided"
    assert status(api_client, "CLM-1002") == "decided"
    assert status(api_client, "CLM-1003") == "waiting"


def test_a_run_that_breaks_is_still_finished(api_client):
    llm = calls(reply="x", failures=[ValueError("bad")] * 3)
    with pytest.raises(ValueError, match="bad"):
        harness.run_queue(1, llm, declines(), InMemorySaver())
    latest = api_client.get("/api/runs/latest").json()
    assert latest["summary"] == "The run stopped before the agent wrote a summary."


def test_cli_runs_the_queue(monkeypatch):
    runs = []
    monkeypatch.setattr(cli, "model", lambda: "model")
    monkeypatch.setattr(cli, "checkpointer", lambda: "saver")
    monkeypatch.setattr(cli, "run_queue", lambda cap, *_: runs.append(cap))
    cli.main([])
    cli.main(["--cap", "5"])
    assert runs == [0, 5]


def test_cli_works_named_claims(monkeypatch):
    worked = []
    monkeypatch.setattr(cli, "model", lambda: "model")
    monkeypatch.setattr(cli, "checkpointer", lambda: "saver")
    monkeypatch.setattr(cli, "claim_graph", lambda llm, saver: f"graph on {llm}")
    monkeypatch.setattr(
        cli, "work_claim", lambda claim_id, agent, _: worked.append((claim_id, agent))
    )
    cli.main(["CLM-1005", "CLM-1006"])
    assert worked == [("CLM-1005", "graph on model"), ("CLM-1006", "graph on model")]


def test_a_stopped_run_is_finished_by_the_next(api_client, monkeypatch):
    saver = InMemorySaver()
    monkeypatch.setattr(cli, "checkpointer", lambda: saver)
    stopping = calls(work("CLM-1001"), work("CLM-1002"), reply="Done.")
    stopping.stop_at = 2
    models = iter([stopping, declines()])
    monkeypatch.setattr(cli, "model", lambda: next(models))
    with pytest.raises(KeyboardInterrupt):
        cli.main(["--cap", "2"])
    stopped = api_client.get("/api/runs/latest").json()
    assert stopped["finished_at"] is None
    assert status(api_client, "CLM-1001") == "decided"

    carrying_on = calls(work("CLM-1002"), reply="Worked two claims.")
    models = iter([carrying_on, declines()])
    cli.main(["--cap", "5"])
    latest = api_client.get("/api/runs/latest").json()
    assert latest["run_id"] == stopped["run_id"]
    assert (latest["cap"], latest["summary"]) == (2, "Worked two claims.")
    assert status(api_client, "CLM-1002") == "decided"
    assert status(api_client, "CLM-1003") == "waiting"
    assert carrying_on.seen[0] == "CLM-1001: decline $0.00 (decided)"


def test_a_run_first_carries_on_with_claims_left_in_progress(api_client, monkeypatch):
    monkeypatch.setattr(harness, "MAX_NUDGES", 0)
    saver = InMemorySaver()
    stopped = calls(("get_claim", {}), decision("decline", 0), reply="Declined.")
    stopped.stop_at = 2
    with pytest.raises(KeyboardInterrupt):
        harness.work_claim("CLM-1004", harness.claim_graph(stopped, saver), None)
    assert status(api_client, "CLM-1004") == "in_progress"
    claim_llm = calls(decision("decline", 0), reply="Declined.")
    queue = calls(reply="Nothing else to do.")
    harness.run_queue(1, queue, claim_llm, saver)
    claim = api_client.get("/api/claims/CLM-1004").json()
    assert (claim["status"], claim["attempts"]) == ("decided", 1)
