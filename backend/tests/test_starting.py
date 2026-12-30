"""One piece of the agent's work at a time, and what becomes of a start."""

import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from sqlalchemy import create_engine, func, select

from backend import agent_service, db
from backend.tests.making import go_quiet, make_run
from backend.tests.test_configuration import current
from backend.tests.test_rounds import (
    CHANGE,
    RECIPE,
    decide,
    dispatch,
    evaluate,
    first_evaluations,
    post,
    shown,
    tried,
)
from backend.tests.tokens import DANA

DISPATCH = ("/api/dispatches", {"agents": 3})
EVALUATION = ("/api/evaluations", {"agents": 3, "claim_set": "held_out", "tiny": True})
ROUND = ("/api/rounds", None)
STARTS = {"A dispatch": DISPATCH, "An evaluation": EVALUATION}
DOWN = httpx.ConnectError("refused")
SLOW = httpx.ReadTimeout("slow")
QUIET = "The agent stopped answering."


def ask(client, start):
    path, body = start
    return client.post(path, json=body, headers=DANA)


def run(client, run_id=1):
    return client.get(f"/api/runs/{run_id}").json()


def refused(reply):
    assert reply.status_code == 409, reply.text
    return reply.json()["detail"]


def count(table):
    with db.session() as database:
        return database.execute(select(func.count()).select_from(table)).scalar_one()


@pytest.mark.parametrize("going", STARTS)
def test_a_second_start_is_refused(client, service, going):
    assert ask(client, STARTS[going]).status_code == 202
    for start in (DISPATCH, EVALUATION, ROUND):
        said = refused(ask(client, start))
        assert said == f"{going} is already running. Try again when it has finished."
    assert (len(service[0]), count(db.runs), count(db.rounds)) == (1, 1, 0)


def test_a_start_is_refused_while_a_round_works(client):
    ask(client, ROUND)
    for claim_set in (None, "evaluation"):
        if claim_set:
            # The round's own evaluation doesn't change what is going.
            dispatch(client, claim_set=claim_set, round_id=1)
        for start in (DISPATCH, EVALUATION, ROUND):
            assert refused(ask(client, start)).startswith(
                "The improver's work on a round is already running."
            )


def test_a_start_goes_ahead_while_a_round_waits(client):
    first_evaluations(client)
    post(client, "/rounds/1/proposals", CHANGE)
    assert "Round 1 is waiting" in refused(ask(client, ROUND))
    assert ask(client, DISPATCH).status_code == 202
    # The review has to wait for the dispatch.
    assert refused(decide(client, 1)).startswith("A dispatch is already running.")
    assert shown(client)["proposals"][0]["decision"] is None


def test_a_resume_isnt_a_piece_of_work(client):
    client.post("/api/claims/CLM-1001/start", json={"run_id": None})
    client.post("/api/claims/CLM-1001/heard")
    assert ask(client, DISPATCH).status_code == 202


def test_of_two_starts_at_the_same_moment_one_goes_through(client):
    together = threading.Barrier(4)

    def start(what):
        together.wait()
        return ask(client, what).status_code

    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(start, (DISPATCH, EVALUATION, ROUND, DISPATCH)))
    assert sorted(codes) == [202, 409, 409, 409]
    assert count(db.runs) + count(db.rounds) == 1


@pytest.mark.parametrize("start", [DISPATCH, EVALUATION, ROUND])
def test_a_quiet_run_is_stopped_by_the_next_start(client, start):
    ask(client, DISPATCH)
    go_quiet(minutes=4)
    assert ask(client, start).status_code == 409
    go_quiet()
    # Only a start looks for quiet work.
    assert run(client)["status"] == "running"
    assert ask(client, start).status_code == 202
    assert (run(client)["status"], run(client)["stop_reason"]) == ("stopped", QUIET)
    # If the agent comes back, it is told.
    assert client.post("/api/runs/1/heard").status_code == 410


def test_a_run_the_agent_speaks_of_goes_on(client):
    ask(client, DISPATCH)
    go_quiet()
    assert client.post("/api/runs/1/heard").status_code == 200
    assert ask(client, DISPATCH).status_code == 409


def test_a_quiet_round_is_stopped_with_its_evaluation(client):
    ask(client, ROUND)
    dispatch(client, claim_set="evaluation", round_id=1)
    go_quiet()
    # The round's word covers its evaluation, which isn't stopped alone.
    assert post(client, "/rounds/1/heard").status_code == 200
    assert ask(client, DISPATCH).status_code == 409
    assert run(client)["status"] == "running"
    go_quiet()
    assert ask(client, DISPATCH).status_code == 202
    assert (shown(client)["stage"], shown(client)["note"]) == ("stopped", QUIET)
    assert (run(client)["status"], run(client)["stop_reason"]) == ("stopped", QUIET)


def test_a_waiting_round_is_never_quiet(client):
    first_evaluations(client, wrong=5)
    post(client, "/rounds/1/proposals", CHANGE)
    go_quiet()
    ask(client, DISPATCH)
    assert shown(client)["stage"] == "change_waiting"
    client.post("/api/runs/4/finish", json={"status": "stopped", "reason": None})
    # Its time counts from the review.
    decide(client, 1)
    assert ask(client, DISPATCH).status_code == 409
    # A verdict already given stands.
    tried(client)
    go_quiet()
    ask(client, DISPATCH)
    assert (shown(client)["stage"], shown(client)["verdict"]) == ("stopped", "kept")


@pytest.mark.parametrize("start", [DISPATCH, EVALUATION])
def test_a_run_the_agent_didnt_take_is_stopped(client, service, start):
    replies = service[1]
    replies.append(DOWN)
    reply = ask(client, start)
    assert reply.status_code == 503
    assert run(client)["status"] == "stopped"
    assert run(client)["stop_reason"] == reply.json()["detail"]
    replies.pop()
    assert ask(client, start).status_code == 202


def test_a_round_the_agent_didnt_take_is_stopped(client, service):
    replies = service[1]
    replies.append(httpx.Response(200, json={"refused": "Not now."}))
    assert refused(ask(client, ROUND)) == "Not now."
    assert (shown(client)["stage"], shown(client)["note"]) == ("stopped", "Not now.")
    replies.pop()
    assert ask(client, ROUND).status_code == 202


def test_a_review_the_agent_didnt_take_is_cleared(client, service):
    replies = service[1]
    first_evaluations(client, wrong=5)
    post(client, "/rounds/1/proposals", CHANGE)
    before = shown(client)
    replies.append(DOWN)
    for decision in ("approved", "rejected"):
        assert decide(client, 1, decision, "No.").status_code == 503
        assert shown(client) == before
        assert count(db.configurations) == 1
    replies.pop()
    assert decide(client, 1).json()["version"] == 2
    tried(client)

    post(client, "/rounds/1/proposals", RECIPE)
    before = shown(client)
    replies.append(DOWN)
    assert decide(client, 2).status_code == 503
    assert shown(client) == before
    assert (before["stage"], before["version"]) == ("recipe_waiting", 2)
    assert (count(db.recipes), current(client)["version"]) == (1, 2)
    replies.pop()
    assert decide(client, 2).json()["latest_recipe"] == 2


def stops_the_round(client, monkeypatch):
    """An agent that can't be reached, while a handler stops the round."""

    def post(*_, **__):
        client.post("/api/rounds/1/stop", headers=DANA)
        raise DOWN

    monkeypatch.setattr(agent_service.httpx, "post", post)


def test_a_round_stopped_before_its_start_is_undone_stays_stopped(client, monkeypatch):
    stops_the_round(client, monkeypatch)
    assert ask(client, ROUND).status_code == 503
    assert shown(client)["note"] == "Stopped by Dana Whitfield."


def test_a_review_of_a_round_stopped_since_stands(client, monkeypatch):
    first_evaluations(client)
    post(client, "/rounds/1/proposals", CHANGE)
    stops_the_round(client, monkeypatch)
    assert decide(client, 1).status_code == 503
    stopped = shown(client)
    assert (stopped["stage"], stopped["version"]) == ("stopped", 2)
    assert stopped["proposals"][0]["decision"] == "approved"


@pytest.mark.parametrize("start", [DISPATCH, EVALUATION, ROUND])
def test_a_timeout_leaves_the_work_going(client, service, start):
    replies = service[1]
    replies.append(SLOW)
    assert ask(client, start).status_code == 504
    going = shown(client)["stage"] if start is ROUND else run(client)["status"]
    assert going == ("first_evaluations" if start is ROUND else "running")
    replies.pop()
    assert ask(client, DISPATCH).status_code == 409


def test_a_timeout_leaves_a_review(client, service):
    first_evaluations(client)
    post(client, "/rounds/1/proposals", CHANGE)
    service[1].append(SLOW)
    assert decide(client, 1).status_code == 504
    assert (shown(client)["stage"], shown(client)["version"]) == ("improving", 2)


def test_a_failed_run_stops_only_itself(client):
    first = make_run("evaluation", "evaluation", True)["run_id"]
    second = make_run()["run_id"]
    body = {"status": "stopped", "reason": "The agent failed (ValueError)."}
    client.post(f"/api/runs/{first}/finish", json=body)
    assert run(client, first)["status"] == "stopped"
    assert run(client, second)["status"] == "running"


def test_a_start_uses_one_connection_and_holds_none_while_it_waits(client, monkeypatch):
    first_evaluations(client)
    post(client, "/rounds/1/proposals", CHANGE)
    engine = create_engine(
        db.database_url(), pool_size=1, max_overflow=0, pool_timeout=2
    )
    monkeypatch.setattr(db, "engine", lambda: engine)
    held = []

    def agent(*_, **__):
        held.append(engine.pool.checkedout())  # pyright: ignore[reportAttributeAccessIssue]
        raise DOWN

    monkeypatch.setattr(agent_service.httpx, "post", agent)
    for start in (DISPATCH, EVALUATION, ("/api/proposals/1/approve", None)):
        assert ask(client, start).status_code == 503
    client.post("/api/rounds/1/stop", headers=DANA)
    assert ask(client, ROUND).status_code == 503
    assert held == [0, 0, 0, 0]
    engine.dispose()


def test_an_evaluation_isnt_created_for_a_round_that_isnt_working(client):
    first_evaluations(client)
    post(client, "/rounds/1/proposals", CHANGE)
    before = count(db.runs)
    assert dispatch(client, claim_set="held_out", round_id=1).status_code == 410
    approved_after = decide(client, 1).json()
    assert approved_after["version"] == 2
    evaluate(client, "held_out", 1)
    assert count(db.runs) == before + 1
