import json

import pytest

from backend import db
from backend.tests.test_runs import decide, dispatch, finish, start
from backend.tests.tokens import DANA

TINY = ["CLM-1015", "CLM-1021", "CLM-1007", "CLM-1017", "CLM-1020"]


def evaluate(client, claim_set="evaluation", tiny=True):
    body = {"kind": "evaluation", "claim_set": claim_set, "tiny": tiny}
    return dispatch(client, **body).json()["run_id"]


def evaluation(client, run_id=1):
    return client.get(f"/api/evaluations/{run_id}", headers=DANA).json()


def test_no_evaluations_yet(client):
    assert client.get("/api/evaluations", headers=DANA).json() == []
    assert client.get("/api/evaluations/1", headers=DANA).status_code == 404
    dispatch(client)
    assert client.get("/api/evaluations", headers=DANA).json() == []
    assert client.get("/api/evaluations/1", headers=DANA).status_code == 404


@pytest.mark.parametrize(
    ("claim_set", "tiny", "count"),
    [
        ("evaluation", False, 25),
        ("evaluation", True, 5),
        ("held_out", False, 25),
        ("held_out", True, 5),
    ],
)
def test_an_evaluation_works_copies_and_leaves_the_queue(
    client, claim_set, tiny, count
):
    before = client.get("/api/claims", headers=DANA).json()
    run_id = evaluate(client, claim_set, tiny)
    copies = client.get(f"/api/runs/{run_id}/claims").json()
    assert len(copies) == count
    first = "CLM-10" if claim_set == "evaluation" else "CLM-11"
    assert all(copy.startswith(f"EV{run_id}-{first}") for copy in copies)
    dates = [client.get(f"/api/claims/{c}").json()["submitted_on"] for c in copies]
    assert dates == sorted(dates)
    start(client, copies[0])
    assert client.get("/api/claims", headers=DANA).json() == before
    finish(client, run_id)
    next_run = dispatch(client).json()["run_id"]
    queue = client.get(f"/api/runs/{next_run}/claims").json()
    assert len(queue) == 26
    assert set(queue).isdisjoint(copies)


def test_the_held_out_claims_are_out_of_reach_without_an_evaluation(client):
    assert client.get("/api/claims/CLM-1101").status_code == 404


def test_a_copy_holds_nothing_from_the_handlers_decisions(client):
    original = client.get("/api/claims/CLM-1021").json()
    evaluate(client)
    copy = client.get("/api/claims/EV1-CLM-1021").json()
    assert copy == {**original, "claim_id": "EV1-CLM-1021", "evaluation_id": 1}
    answers = json.loads((db.DATA / "evals/decisions.json").read_text("utf-8"))
    answer = next(a for a in answers if a["claim_id"] == "CLM-1021")
    assert answer["reason"] not in json.dumps(copy)
    assert set(answer) & set(copy) == {"claim_id", "decision"}
    assert copy["decision"] is None


def test_a_copy_over_the_limit_cant_be_signed_off(client, told):
    evaluate(client)
    start(client, "EV1-CLM-1015")
    held = decide(client, "EV1-CLM-1015", "approve", 2000).json()
    assert held["status"] == "awaiting_signoff"
    reply = client.post("/api/claims/EV1-CLM-1015/sign-off", headers=DANA)
    assert reply.status_code == 409
    assert "a copy made for an evaluation" in reply.json()["detail"]
    assert client.get("/api/claims/EV1-CLM-1015").json() == held
    assert told == []


def test_the_scoreboard_scores_an_evaluation_once_it_ends(client):
    run_id = evaluate(client)
    for claim, *answer in (
        ("CLM-1015", "approve", 2000),
        ("CLM-1021", "approve", 785),
        ("CLM-1007", "approve", 51),
        ("CLM-1017", "decline", 0),
    ):
        start(client, f"EV1-{claim}")
        decide(client, f"EV1-{claim}", *answer)
    client.post(
        "/api/claims/EV1-CLM-1015/model-calls",
        json={
            "run_id": run_id,
            "input_tokens": 900,
            "output_tokens": 60,
            "cost": 0.01,
            "seconds": 5,
            "steps": [],
        },
    )
    client.post(
        "/api/claims/EV1-CLM-1015/work",
        json={"run_id": run_id, "started_at": "2026-12-28T00:00:00", "seconds": 20},
    )

    running = evaluation(client)
    assert (running["status"], running["scores"]) == ("running", None)
    assert [c["copy_of"] for c in running["claims"]] == TINY
    assert [c["right"] for c in running["claims"]] == [False, False, True, False, None]
    assert running["claims"][-1]["mistake_cost"] is None

    finish(client, run_id)
    ended = evaluation(client)
    # The last claim was never decided, so it counts as a needless referral.
    assert [c["mistake_cost"] for c in ended["claims"]] == [2000, 40, 1, 1500, 50]
    assert ended["claims"][0]["reason"] == "Covered."
    assert ended["claims"][0]["handler_decision"] == "decline"
    assert ended["claims"][1]["handler_payout"] == 825
    assert ended["scores"] == {
        "decision_accuracy": 0.4,
        "accuracy": 0.2,
        "cost_of_mistakes": 3591,
        "straight_through": 0.8,
        # The four decided claims get a B from the stand-in, and the other an F.
        "grade": 1.6,
        "graded": 5,
        "cost_per_claim": 0.002,
        "seconds_per_claim": 4,
        "model_seconds_per_claim": 1,
    }
    del ended["claims"]
    assert client.get("/api/evaluations", headers=DANA).json() == [ended]


def test_a_stopped_evaluation_shows_as_stopped_newest_first(client):
    evaluate(client)
    start(client, "EV1-CLM-1015")
    finish(client, 1, "stopped")
    evaluate(client, "held_out")
    shown = client.get("/api/evaluations", headers=DANA).json()
    assert [(e["run_id"], e["status"]) for e in shown] == [
        (2, "running"),
        (1, "stopped"),
    ]
    assert [e["claim_count"] for e in shown] == [5, 5]


def test_an_evaluation_is_started_with_its_set_and_n(client, service):
    sent, _ = service
    body = {"agents": 5, "claim_set": "held_out", "tiny": True}
    reply = client.post("/api/evaluations", json=body, headers=DANA)
    assert reply.status_code == 202
    assert sent == [{"operation": "work_run", "run_id": 1}]
    run = client.get("/api/runs/1").json()
    assert reply.json() == run
    assert body | {"kind": "evaluation", "status": "running"} == {
        name: run[name] for name in (*body, "kind", "status")
    }
    wrong = client.post(
        "/api/evaluations", json={**body, "claim_set": "queue"}, headers=DANA
    )
    assert wrong.status_code == 422
