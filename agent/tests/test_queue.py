import pytest

from agent import __main__ as cli
from agent import queue
from agent.tests.stubs import calls, decision, timeouts


def work(claim_id):
    return ("work_claim", {"claim_id": claim_id})


def todos(*items):
    return (
        "write_todos",
        {"todos": [{"content": c, "status": s} for c, s in items]},
    )


def declines(claim_id):
    return calls(decision("decline", 0, claim_id), reply="Declined.")


def failing():
    return calls(reply="x", failures=timeouts(9))


def claim_models(**scripts):
    """Give each claim its stub models in turn; any other claim is declined."""

    def pick(claim_id):
        key = claim_id.replace("-", "_")
        models = scripts.get(key)
        return models.pop(0) if models else declines(claim_id)

    return pick


def status(api, claim_id):
    return api.get(f"/api/claims/{claim_id}").json()["status"]


def run(cap, llm, claim_llm=None, reported=None):
    return queue.run_queue(
        cap,
        "queue-test",
        llm,
        claim_llm or claim_models(),
        (reported if reported is not None else []).append,
    )


def test_a_run_plans_works_and_summarizes(api):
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
    reported = []
    summary = run(3, llm, reported=reported)
    assert summary == "Worked three claims: three declined."
    latest = api.get("/api/runs/latest").json()
    assert latest["cap"] == 3
    assert latest["summary"] == summary
    assert latest["todos"] == [{"content": c, "status": s} for c, s in done]
    assert reported == [f"CLM-100{i}: decline $0.00 (decided)" for i in (1, 2, 3)]
    assert [status(api, f"CLM-100{i}") for i in (1, 2, 3, 4)] == [
        "decided",
        "decided",
        "decided",
        "waiting",
    ]


def test_the_waiting_list_shows_the_cap(api):
    tools = queue.queue_tools(queue.QueueRun(1, 5, lambda _: None))
    listing = tools[0].invoke({})
    lines = listing.splitlines()
    assert len(lines) == 26
    assert lines[-1] == "You may work 5 more claims in this run."
    assert "CLM-1001 | trip_delay | $420.00" in listing
    uncapped_run = queue.QueueRun(1, 0, lambda _: None)
    uncapped = queue.queue_tools(uncapped_run)
    assert uncapped[0].invoke({}).endswith("This run has no cap.")
    assert len(uncapped_run.missed()) == 25


def test_the_cap_is_kept(api):
    llm = calls(work("CLM-1001"), work("CLM-1002"), work("CLM-1003"), reply="Done.")
    reported = []
    run(2, llm, reported=reported)
    assert reported[-1] == (
        "The cap of 2 claims for this run is reached. Leave CLM-1003 waiting."
    )
    assert status(api, "CLM-1003") == "waiting"


def test_a_failing_claim_does_not_stop_the_run(api):
    llm = calls(
        work("CLM-1001"),
        work("CLM-1002"),
        work("CLM-1003"),
        work("CLM-1002"),
        reply="Done; CLM-1002 is left for a handler.",
    )
    reported = []
    run(3, llm, claim_models(CLM_1002=[failing(), failing()]), reported)
    assert reported[1].endswith("back in the queue")
    assert reported[2] == "CLM-1003: decline $0.00 (decided)"
    assert reported[3].endswith("left for a handler")
    assert status(api, "CLM-1002") == "needs_handler"
    assert api.get("/api/runs/latest").json()["finished_at"]


def test_missed_claims_send_the_agent_back(api):
    llm = calls(work("CLM-1001"), "Done too early.", work("CLM-1002"), reply="Done.")
    summary = run(2, llm)
    assert summary == "Done."
    nudge = next(m for m in llm.seen if m.startswith("Before you finish"))
    assert "CLM-1002" in nudge
    assert "CLM-1003" not in nudge
    assert status(api, "CLM-1002") == "decided"
    assert status(api, "CLM-1003") == "waiting"


def test_the_agent_is_not_sent_back_for_ever(api, monkeypatch):
    monkeypatch.setattr(queue, "MAX_NUDGES", 2)
    llm = calls("First.", "Second.", reply="Third.")
    assert run(1, llm) == "Third."
    assert status(api, "CLM-1001") == "waiting"


def test_the_cap_counts_claims_not_attempts(api):
    llm = calls(
        work("CLM-1001"),
        work("CLM-1002"),
        work("CLM-1001"),
        work("CLM-1003"),
        reply="Done.",
    )
    run(2, llm, claim_models(CLM_1001=[failing(), declines("CLM-1001")]))
    assert status(api, "CLM-1001") == "decided"
    assert status(api, "CLM-1002") == "decided"
    assert status(api, "CLM-1003") == "waiting"


def test_a_run_that_breaks_is_still_finished(api):
    llm = calls(reply="x", failures=[ValueError("bad"), ValueError("bad")] * 3)
    with pytest.raises(ValueError, match="bad"):
        run(1, llm)
    latest = api.get("/api/runs/latest").json()
    assert latest["summary"] == "The run stopped before the agent wrote a summary."


def test_cli_runs_the_queue(monkeypatch, capsys):
    runs = []
    monkeypatch.setattr(
        cli, "run_queue", lambda cap, thread_id: runs.append(cap) or "Summary."
    )
    cli.main([])
    cli.main(["--cap", "5"])
    assert runs == [0, 5]
    assert capsys.readouterr().out == "Summary.\nSummary.\n"


def test_cli_works_named_claims(monkeypatch, capsys):
    monkeypatch.setattr(cli, "work_claim", lambda claim_id: f"{claim_id}: done")
    cli.main(["CLM-1005", "CLM-1006"])
    assert capsys.readouterr().out == "CLM-1005: done\nCLM-1006: done\n"
