import json

import pytest
from sqlalchemy import select

from backend import db
from backend.tests.evaluations import evaluate
from backend.tests.jev import answers
from backend.tests.test_configuration import LUNA, current
from backend.tests.test_runs import dispatch, finish, start
from backend.tests.tokens import DANA

SETS = ["evaluation", "held_out", "held_out"]
CHANGE = {
    "kind": "change",
    "instructions": "Decide the claim with care.",
    **LUNA,
    "reason": "It approves too much.",
}
RECIPE = {"kind": "recipe", "recipe": "1. Look first.", "reason": "It guessed."}
SPENT = {"input_tokens": 10, "output_tokens": 5}


def post(client, path, body=None):
    return client.post(f"/api/runs{path}", json=body)


def work_of(client, round_id=1):
    return client.get(f"/api/runs/rounds/{round_id}")


def create(client):
    """Start a round as a handler does, and return what the agent then gets."""
    started = client.post("/api/rounds", headers=DANA)
    if started.is_error:
        return started
    return work_of(
        client, client.get("/api/rounds", headers=DANA).json()[0]["round_id"]
    )


def shown(client, round_id=1):
    return client.get(f"/api/rounds/{round_id}", headers=DANA).json()


def view(client, round_id=1):
    return client.get(f"/api/runs/rounds/{round_id}/view").json()


def decide(client, proposal_id, decision="approved", reason=None, round_id=1):
    """Review a proposal as a handler does, and return what the agent then gets."""
    path = f"/api/proposals/{proposal_id}"
    if decision == "approved":
        reply = client.post(f"{path}/approve", headers=DANA)
    else:
        reply = client.post(f"{path}/reject", json={"reason": reason}, headers=DANA)
    return reply if reply.is_error else work_of(client, round_id)


def first_evaluations(client, **worked):
    """Open a round and run what the current version still needs."""
    opened = create(client).json()
    for claim_set in opened["sets"]:
        evaluate(client, claim_set, opened["round_id"], **worked)
    return post(client, f"/rounds/{opened['round_id']}/improving").json()


def approved_change(client, round_id=1, **changes):
    made = post(client, f"/rounds/{round_id}/proposals", CHANGE | changes)
    return decide(client, made.json()["proposal_id"], round_id=round_id).json()


def tried(client, round_id=1, **worked):
    """Evaluate the version under test and settle it."""
    plan = post(client, f"/rounds/{round_id}/evaluations").json()
    for claim_set in plan["sets"]:
        evaluate(client, claim_set, round_id, **worked)
    return post(client, f"/rounds/{round_id}/settle").json()


def close(client, round_id=1, stage="finished", note=None):
    body = {"stage": stage, "note": note}
    return post(client, f"/rounds/{round_id}/finish", body)


def set_limit(client, limit):
    settings = client.get("/api/settings", headers=DANA).json()["settings"]
    body = settings | {"round_limit": limit}
    assert client.put("/api/settings", json=body, headers=DANA).status_code == 200


def test_a_round_from_start_to_finish(client):
    opened = create(client).json()
    assert (opened["stage"], opened["sets"]) == ("first_evaluations", SETS)
    assert opened["improver"]["reasoning_effort"] == "medium"
    evaluate(client, "evaluation", 1, wrong=5)
    assert shown(client)["progress"] == {"started": 1, "planned": 3}
    evaluate(client, "held_out", 1, wrong=5)
    evaluate(client, "held_out", 1, wrong=7)
    assert post(client, "/rounds/1/improving").json()["stage"] == "improving"
    assert shown(client)["progress"] is None

    post(client, "/rounds/1/calls", SPENT | {"cost": 0.01})
    post(client, "/rounds/1/proposals", CHANGE)
    waiting = shown(client)
    assert waiting["stage"] == "change_waiting"
    (proposal,) = waiting["proposals"]
    assert (proposal["based_on"], proposal["decision"]) == (1, None)
    assert proposal["before"] == proposal["after"] == LUNA
    assert {line["kind"] for line in proposal["lines"]} >= {"added", "removed"}
    assert current(client)["version"] == 1

    assert decide(client, 1, "rejected", "Too vague.").json()["version"] is None
    assert approved_change(client)["version"] == 2
    assert current(client)["version"] == 1
    verdict = tried(client, wrong=1)
    assert (verdict["version"], verdict["kept"]) == (2, True)
    assert verdict["current_version"] == 2
    assert verdict["held_out_before"]["accuracy"] == pytest.approx(0.76)
    assert verdict["held_out_after"]["accuracy"] == pytest.approx(0.96)
    assert verdict["evaluation_after"]["runs"] == 1

    recipe = post(client, "/rounds/1/proposals", RECIPE).json()["proposal_id"]
    assert shown(client)["stage"] == "recipe_waiting"
    assert decide(client, recipe).json()["latest_recipe"] == 2
    assert close(client).status_code == 200

    done = shown(client)
    assert (done["stage"], done["verdict"]) == ("finished", "kept")
    assert done["why"] == "It improved by more than the noise: accuracy."
    assert (done["recipe_version"], done["base_version"]) == (1, 1)
    assert (done["version"], done["reason"]) == (2, "It approves too much.")
    assert done["before"] == verdict["held_out_before"]
    assert done["after"] == verdict["held_out_after"]
    assert done["settings"]["round_limit"] == 0.5
    assert done["note"] is None
    # Six evaluations of 25 claims, the judge on each, and the improver's own call.
    assert done["cost"] == pytest.approx(150 * 0.001 + 150 * 0.00004 + 0.01)
    assert [
        (p["decision"], p["decision_reason"], p["decided_by"])
        for p in done["proposals"]
    ] == [
        ("rejected", "Too vague.", "Dana Whitfield"),
        ("approved", None, "Dana Whitfield"),
        ("approved", None, "Dana Whitfield"),
    ]
    assert all(p["decided_at"] for p in done["proposals"])
    listed = client.get("/api/configuration/versions", headers=DANA).json()
    assert [(v["version"], v["round_id"], v["held_out"]["runs"]) for v in listed] == [
        (2, 1, 2),
        (1, None, 2),
    ]
    recipes = client.get("/api/recipes", headers=DANA).json()
    assert [(r["version"], r["round_id"]) for r in recipes] == [(2, 1), (1, None)]
    # The next round follows the new recipe, and has the scores it needs.
    second = create(client).json()
    assert (second["sets"], second["recipe"]) == ([], "1. Look first.")
    assert second["stage"] == "improving"


def test_scores_leave_out_every_other_evaluation(client, judge):
    create(client)
    evaluate(client, "held_out", wrong=20)
    evaluate(client, "held_out", 1, tiny=True, wrong=5)
    evaluate(client, "held_out", 1, status="stopped", wrong=20)

    async def broken(**call):
        raise TimeoutError

    was, judge.reply = judge.reply, broken
    evaluate(client, "held_out", 1, wrong=20)
    judge.reply = was
    (version,) = client.get("/api/configuration/versions", headers=DANA).json()
    assert version["held_out"] is None
    evaluate(client, "held_out", 1)
    (version,) = client.get("/api/configuration/versions", headers=DANA).json()
    assert (version["held_out"]["runs"], version["held_out"]["accuracy"]) == (1, 1)


def test_the_improver_sees_the_held_out_scores_and_nothing_else_of_them(client, judge):
    first = create(client).json()

    async def reply(**call):
        # The claims in the evaluation differ in how well they're explained.
        likely = len(judge.calls) % 10 / 10
        return answers(0, 0, 1 - likely, likely)

    judge.reply = reply
    for claim_set in first["sets"]:
        evaluate(client, claim_set, 1, wrong=3)
    post(client, "/rounds/1/improving")
    seen = view(client)
    text = json.dumps(seen)
    with db.session() as database:
        found = database.execute(select(db.handler_decisions)).mappings().all()
    records = {record["claim_id"]: record for record in found}
    held_out = [r for r in found if r["claim_set"] == "held_out"]
    assert len(held_out) == 25
    for record in held_out:
        assert record["claim_id"] not in text
        assert json.dumps(record["reason"])[1:-1] not in text
        assert json.dumps(record["reference"])[1:-1] not in text or any(
            r["reference"] == record["reference"]
            for r in found
            if r["claim_set"] == "evaluation"
        )
    assert seen["scores"]["held_out_set"]["runs"] == 2
    assert seen["scores"]["held_out_set"]["accuracy"] == pytest.approx(0.88)

    own = seen["evaluation_set"]
    assert len(own["wrong"]) == 3
    wrong = own["wrong"][0]
    answer = records[wrong["claim_id"]]
    assert wrong["handler"]["reason"] == answer["reason"]
    assert wrong["agent"]["reason"].startswith("The agent's reason")
    weakest = own["right_but_explained_least_well"]
    grades = [claim["judge"]["grade"] for claim in weakest]
    assert len(grades) == 5
    assert grades == sorted(grades)
    with db.session() as database:
        scores = database.execute(
            select(db.grades.c.score)
            .where(db.grades.c.claim_id.like("EV1-%"))
            .order_by(db.grades.c.score)
        ).scalars()
        lowest = list(scores)[:8]
    # At most the three wrong ones can come before the five shown.
    assert grades[-1] <= round(lowest[-1], 2)
    for claim in [*own["wrong"], *weakest]:
        assert claim["judge"]["same_grounds"] is True
        assert claim["judge"]["same_section"] is False
    assert seen["objectives_on_the_held_out_set"] == {"accuracy": 0.6, "grade": 1.0}
    assert seen["noise"]["model_seconds_per_claim"] == 0.15
    assert seen["tolerance"]["cost_per_claim"] == 1.0
    assert len(seen["models_allowed"]) == 3
    assert seen["earlier_rounds"] == []


def test_the_improver_sees_earlier_rounds(client):
    first_evaluations(client)
    approved_change(client)
    assert tried(client)["kept"] is False
    close(client)
    create(client)
    (earlier,) = view(client, 2)["earlier_rounds"]
    assert (earlier["verdict"], earlier["version"]) == ("rolled_back", 2)
    assert earlier["why"] == "Nothing improved by more than the noise."


def test_a_change_must_use_a_model_allowed(client):
    first_evaluations(client)
    reply = post(client, "/rounds/1/proposals", CHANGE | {"model": "openai/gpt-9"})
    assert reply.status_code == 409
    assert "isn't one of the models allowed" in reply.json()["detail"]
    effort = CHANGE | {"reasoning_effort": "high"}
    assert post(client, "/rounds/1/proposals", effort).status_code == 409
    assert shown(client)["proposals"] == []


def test_only_the_proposal_waiting_can_be_decided(client):
    first_evaluations(client)
    post(client, "/rounds/1/proposals", CHANGE)
    decide(client, 1, "rejected", "No.")
    post(client, "/rounds/1/proposals", CHANGE)
    assert decide(client, 1).status_code == 409
    assert decide(client, 9).status_code == 404
    assert shown(client)["stage"] == "change_waiting"
    assert decide(client, 2).status_code == 200


def test_evaluations_that_dont_fit_roll_the_version_back(client):
    # The first evaluations cost 0.15 and the judge 0.003. Three more could cost 0.15.
    set_limit(client, 0.25)
    first_evaluations(client, cost=0.002)
    approved_change(client)
    plan = post(client, "/rounds/1/evaluations").json()
    assert plan["sets"] == []
    assert plan["verdict"]["kept"] is False
    assert plan["verdict"]["why"] == (
        "Its evaluations could cost about $0.15, and $0.10 of the round's limit was "
        "left."
    )
    assert shown(client)["verdict"] == "rolled_back"
    assert current(client)["version"] == 1


def test_a_model_with_no_runs_is_estimated_from_the_larger_price_ratio(client):
    # Gemini's input is 3 times Luna's price and its output 5 times, so 75 claims at
    # 0.005 each come to 0.375.
    first_evaluations(client)
    gemini = {"model": "google/gemini-3.5-flash-lite", "reasoning_effort": "low"}
    set_limit(client, 0.44)
    close(client)
    create(client)
    approved_change(client, 2, **gemini)
    assert post(client, "/rounds/2/evaluations").json()["sets"] == SETS
    post(client, "/rounds/2/stop")
    client.post("/api/rounds/2/stop", headers=DANA)
    set_limit(client, 0.37)
    create(client)
    approved_change(client, 3, **gemini)
    assert (
        "about $0.38"
        in (post(client, "/rounds/3/evaluations").json()["verdict"]["why"])
    )


def test_an_evaluation_that_costs_more_than_is_left_is_refused(client):
    set_limit(client, 0.06)
    create(client)
    # Nothing has run yet, so there is nothing to estimate the first from.
    evaluate(client, "evaluation", 1)
    evaluate(client, "held_out", 1)
    third = dispatch(client, kind="evaluation", claim_set="held_out", round_id=1)
    assert third.status_code == 410
    # So the current version has nothing to compare a change with.
    stopped = post(client, "/rounds/1/improving").json()
    assert stopped["stage"] == "stopped"
    assert "cut short" in shown(client)["note"]
    assert current(client)["version"] == 1


def test_no_claim_starts_once_the_limit_is_spent(client):
    create(client)
    run = dispatch(client, kind="evaluation", claim_set="evaluation", round_id=1)
    first, second, *_ = client.get(f"/api/runs/{run.json()['run_id']}/claims").json()
    assert start(client, first).status_code == 200
    post(client, "/rounds/1/calls", SPENT | {"cost": 0.5})
    refused = start(client, second)
    assert refused.status_code == 410
    assert "spent its limit" in refused.json()["detail"]
    # A handler's queue has no limit.
    assert start(client, "CLM-1001").status_code == 200


def test_evaluations_cut_short_roll_the_version_back(client):
    first_evaluations(client)
    approved_change(client)
    post(client, "/rounds/1/evaluations")
    evaluate(client, "evaluation", 1)
    evaluate(client, "held_out", 1, status="stopped")
    verdict = post(client, "/rounds/1/settle").json()
    assert (verdict["kept"], verdict["why"]) == (
        False,
        "Its evaluations were cut short.",
    )


def test_a_version_that_couldnt_be_graded_is_rolled_back(client, judge):
    first_evaluations(client, wrong=5)
    approved_change(client)

    async def broken(**call):
        raise TimeoutError

    judge.reply = broken
    verdict = tried(client)
    assert (verdict["kept"], verdict["why"]) == (
        False,
        "The judge couldn't grade its evaluations.",
    )


def test_first_evaluations_not_graded_stop_the_round(client, judge):
    async def broken(**call):
        raise TimeoutError

    judge.reply = broken
    assert first_evaluations(client)["stage"] == "stopped"
    assert "couldn't grade" in shown(client)["note"]


@pytest.mark.parametrize("waiting", [True, False])
def test_a_round_stopped_before_its_verdict_leaves_the_current_version(client, waiting):
    first_evaluations(client)
    if waiting:
        post(client, "/rounds/1/proposals", CHANGE)
    else:
        approved_change(client)
        post(client, "/rounds/1/evaluations")
    assert client.post("/api/rounds/1/stop", headers=DANA).status_code == 200
    stopped = shown(client)
    assert (stopped["stage"], stopped["note"]) == (
        "stopped",
        "Stopped by Dana Whitfield.",
    )
    assert stopped["verdict"] == (None if waiting else "stopped")
    assert current(client)["version"] == 1
    states = [
        v["state"]
        for v in client.get("/api/configuration/versions", headers=DANA).json()
    ]
    assert states == (["kept"] if waiting else ["stopped", "kept"])
    assert client.post("/api/rounds/1/stop", headers=DANA).status_code == 409
    if waiting:
        assert decide(client, 1).status_code == 409


def test_a_round_stopped_after_its_verdict_keeps_the_new_version(client):
    first_evaluations(client, wrong=5)
    approved_change(client)
    tried(client)
    client.post("/api/rounds/1/stop", headers=DANA)
    assert (shown(client)["stage"], shown(client)["verdict"]) == ("stopped", "kept")
    assert current(client)["version"] == 2


def test_nothing_is_recorded_for_a_stopped_round(client):
    first_evaluations(client)
    approved_change(client)
    post(client, "/rounds/1/evaluations")
    created = dispatch(client, kind="evaluation", claim_set="held_out", round_id=1)
    run_id = created.json()["run_id"]
    first, second, *_ = client.get(f"/api/runs/{run_id}/claims").json()
    start(client, first)
    client.post("/api/rounds/1/stop", headers=DANA)
    spent = shown(client)["cost"]

    call = {"run_id": run_id, **SPENT, "cost": 1, "seconds": 1, "steps": []}
    replies = [
        start(client, second),
        client.post(f"/api/claims/{first}/model-calls", json=call),
        finish(client, run_id),
        dispatch(client, kind="evaluation", claim_set="held_out", round_id=1),
        post(client, "/rounds/1/calls", SPENT | {"cost": 1}),
        post(client, "/rounds/1/proposals", RECIPE),
        post(client, "/rounds/1/evaluations"),
        post(client, "/rounds/1/settle"),
        post(client, "/rounds/1/improving"),
        client.get("/api/runs/rounds/1/view"),
        work_of(client),
        post(client, "/rounds/1/heard"),
        close(client),
    ]
    assert [reply.status_code for reply in replies] == [410] * len(replies)
    assert shown(client)["cost"] == spent
    # Its evaluation was stopped with it, and says why.
    run = client.get(f"/api/runs/{run_id}").json()
    assert (run["status"], run["stop_reason"]) == (
        "stopped",
        "Stopped by Dana Whitfield.",
    )


def test_one_round_at_a_time(client):
    first_evaluations(client)
    post(client, "/rounds/1/proposals", CHANGE)
    second = create(client)
    assert second.status_code == 409
    assert "Round 1 is waiting for a handler" in second.json()["detail"]


def test_the_agent_isnt_given_a_round_that_waits(client):
    first_evaluations(client)
    post(client, "/rounds/1/proposals", CHANGE)
    path = "/api/runs/rounds/1/proposals"
    for refused in (work_of(client), client.get(f"{path}/1")):
        assert refused.status_code == 409
        assert "waiting for a handler" in refused.json()["detail"]
    decide(client, 1, "rejected", "Too vague.")
    assert client.get(f"{path}/1").json() == {
        "decision": "rejected",
        "reason": "Too vague.",
    }
    assert client.get(f"{path}/2").status_code == 404
    assert client.get("/api/runs/rounds/2/proposals/1").status_code == 404


def test_a_round_keeps_its_settings(client):
    first_evaluations(client, wrong=5)
    settings = client.get("/api/settings", headers=DANA).json()["settings"]
    body = settings | {"accuracy_floor": 1, "round_limit": 0.01}
    client.put("/api/settings", json=body, headers=DANA)
    approved_change(client)
    assert tried(client, wrong=1)["kept"] is True
    assert shown(client)["settings"] == settings


@pytest.mark.parametrize(
    ("change", "verdict", "note"),
    [
        (False, None, "The improver proposed no change that was approved."),
        (True, "rolled_back", None),
    ],
)
def test_a_round_that_ends_without_an_evaluation(client, change, verdict, note):
    first_evaluations(client)
    if change:
        approved_change(client)
    close(client)
    done = shown(client)
    assert (done["stage"], done["verdict"], done["note"]) == ("finished", verdict, note)
    assert done["why"] == ("It was never evaluated." if change else None)
    assert current(client)["version"] == 1


def test_the_limit_spent_after_the_verdict_leaves_the_verdict(client):
    first_evaluations(client, wrong=5)
    approved_change(client)
    tried(client)
    left = post(client, "/rounds/1/calls", SPENT | {"cost": 0.5}).json()["left"]
    assert left < 0
    close(client)
    done = shown(client)
    assert (done["verdict"], done["note"]) == ("kept", "The round spent its limit.")
    assert len(client.get("/api/recipes", headers=DANA).json()) == 1


def test_evaluations_need_a_version_under_test(client):
    first_evaluations(client)
    reply = post(client, "/rounds/1/evaluations")
    assert reply.status_code == 409
    assert "Propose a change first" in reply.json()["detail"]
    assert post(client, "/rounds/1/settle").status_code == 409
    approved_change(client)
    tried(client)
    assert post(client, "/rounds/1/evaluations").status_code == 409


def test_with_a_model_of_your_own_nothing_is_estimated(client, monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "some/free-model")
    opened = create(client).json()
    own = {"model": "some/free-model", "reasoning_effort": "default"}
    assert opened["improver"] == own
    assert [m["model"] for m in opened["models"]] == ["some/free-model"]
    run = dispatch(client, kind="evaluation", claim_set="held_out", round_id=1).json()
    assert run["model"] == "some/free-model"


def test_no_such_round(client):
    assert client.get("/api/rounds", headers=DANA).json() == []
    assert client.get("/api/rounds/7", headers=DANA).status_code == 404
    assert post(client, "/rounds/7/settle").status_code == 404


def test_handlers_actions_go_to_the_agent(client, service):
    sent, _ = service
    first_evaluations(client)
    for _ in range(2):
        post(client, "/rounds/1/proposals", CHANGE)
        reject = client.post(
            "/api/proposals/1/reject", json={"reason": ""}, headers=DANA
        )
        assert reject.status_code == 422
        decide(client, len(sent), "rejected", "No.")
    assert sent == [
        {"operation": "work_round", "round_id": 1},
        {"operation": "carry_round_on", "round_id": 1, "proposal_id": 1},
        {"operation": "carry_round_on", "round_id": 1, "proposal_id": 2},
    ]
