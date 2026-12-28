import asyncio
import json
import time

import httpx
import pytest
from sqlalchemy import QueuePool

from backend import db, main
from backend.judge import DEADLINE, grade_of
from backend.tests.jev import COST, answers
from backend.tests.test_evaluations import TINY, evaluate, evaluation
from backend.tests.test_runs import decide, dispatch, finish, start

LABELS = {a["claim_id"]: a for a in json.loads(db.read("evals/decisions.json"))}


def decide_all(client, run_id=1):
    for claim_id in client.get(f"/api/runs/{run_id}/claims").json():
        start(client, claim_id)
        decide(client, claim_id, "decline", 0)


def test_the_letter_is_the_most_likely_level():
    grade = grade_of(answers(0, 0.4, 0.35, 0.25))
    assert grade
    # Rounded, 1.85 would be a B.
    assert (grade.score, grade.letter) == (pytest.approx(1.85), "C")
    assert (grade.same_grounds, grade.same_section) == (0.9, 0.2)
    assert grade_of(answers()) is None


def test_an_evaluations_grades(client, judge):
    """An A, a C, a claim the judge fails on, one without probabilities, and one the
    agent never decided."""
    replies = {
        "CLM-1015": answers(0, 0, 0, 1),
        "CLM-1021": answers(0, 1, 0, 0),
        "CLM-1017": answers(),
    }
    reasons = {LABELS[c]["reason"]: reply for c, reply in replies.items()}

    async def reply(state, **_):
        found = reasons.get(state["handler"]["reason"])
        if found is None:
            raise httpx.ConnectError("The judge is away")
        return found

    judge.reply = reply
    evaluate(client)
    for claim_id in TINY[:4]:
        start(client, f"EV1-{claim_id}")
        decide(client, f"EV1-{claim_id}", "decline", 0)
    assert evaluation(client)["claims"][0]["grade"] is None
    assert finish(client, 1).status_code == 200

    shown = evaluation(client)
    assert [c["grade"] and c["grade"]["letter"] for c in shown["claims"]] == [
        "A",
        "C",
        None,
        None,
        "F",
    ]
    assert shown["claims"][0]["grade"] == {
        "score": 3,
        "letter": "A",
        "same_grounds": 0.9,
        "same_section": 0.2,
    }
    # The F counts, and the two not graded don't: 3, 1 and 0.
    assert shown["scores"]["grade"] == pytest.approx(4 / 3)
    assert shown["scores"]["graded"] == 3
    # The undecided claim was never sent, and the cost isn't the claim agent's.
    assert len(judge.calls) == 4
    assert shown["judge_cost"] == pytest.approx(3 * COST)
    assert shown["scores"]["cost_per_claim"] == 0


def test_what_the_judge_is_asked(client, judge, monkeypatch):
    monkeypatch.setenv("OPENROUTER_ORIGIN", "http://127.0.0.1:1")
    evaluate(client)
    decide_all(client)
    finish(client, 1)
    label = LABELS["CLM-1015"]
    call = next(
        c for c in judge.calls if c["state"]["handler"]["reason"] == label["reason"]
    )
    assert (call["server_url"], call["timeout_ms"]) == ("http://127.0.0.1:1", 10_000)
    assert call["retries"] is None
    assert call["model"] == "typesafe/jev-1.13"
    assert list(call["questions"]) == ["grade", "same_grounds", "same_section"]
    assert call["state"] == {
        "handler": {k: label[k] for k in ("decision", "reason", "reference")},
        "agent": {
            "decision": "decline",
            "rationale": "Covered. (Policy wording, section 3. Trip Delay)",
        },
    }


def test_nothing_of_the_database_is_held_while_grading(client, judge, monkeypatch):
    evaluate(client)
    decide_all(client)
    turns = asyncio.Semaphore(1)
    monkeypatch.setattr(main.app.state, "turns", turns)
    pool = db.engine().pool
    assert isinstance(pool, QueuePool)
    held = []

    async def reply(**_):
        held.append((turns.locked(), pool.checkedout()))
        return answers(0, 0, 1, 0)

    judge.reply = reply
    assert finish(client, 1).status_code == 200
    assert held == [(False, 0)] * 5


def test_a_judge_that_never_answers_is_cut_off(client, judge, monkeypatch):
    assert DEADLINE == 12
    monkeypatch.setattr("backend.judge.DEADLINE", 0.2)

    async def never(**_):
        await asyncio.Event().wait()

    judge.reply = never
    evaluate(client, tiny=False)
    decide_all(client)
    started = time.monotonic()
    assert finish(client, 1).status_code == 200
    assert time.monotonic() - started < 5
    assert len(judge.calls) == 25
    shown = evaluation(client)
    assert [c["grade"] for c in shown["claims"]] == [None] * 25
    assert (shown["scores"]["grade"], shown["scores"]["graded"]) == (None, 0)


def test_the_judge_is_only_asked_about_finished_evaluations(client, judge, monkeypatch):
    evaluate(client)
    decide_all(client)
    finish(client, 1, "stopped")
    dispatch(client)
    finish(client, 2)
    # Nor with a free model, when even an undecided claim isn't graded.
    evaluate(client)
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    finish(client, 3)
    assert judge.calls == []
    assert evaluation(client)["scores"]["grade"] is None
    assert evaluation(client, 3)["scores"]["grade"] is None


def test_a_claim_shows_the_agent_nothing_of_the_handlers_or_the_judge(client):
    evaluate(client)
    decide_all(client)
    finish(client, 1)
    shown = client.get("/api/claims/EV1-CLM-1015").text
    label = LABELS["CLM-1015"]
    assert label["reason"] not in shown
    assert label["reference"] not in shown
    assert "grade" not in shown
