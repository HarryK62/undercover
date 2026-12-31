"""A handler deciding a claim that the agent referred to them."""

import pytest
from sqlalchemy import select

from backend import db
from backend.tests.decisions import calculated, decide
from backend.tests.test_runs import dispatch, start
from backend.tests.test_write import at_once
from backend.tests.tokens import DANA, MARCUS

CLAIM = "/api/claims/CLM-1010"
WHY = "The customer had been drinking when it happened."
SECTION = "9. General Exclusions"


def line(description, amount, kind="expense", quantity=1):
    return {
        "description": description,
        "amount": amount,
        "quantity": quantity,
        "kind": kind,
        "nights": 0,
        "hours": 0,
    }


EXAM = line("Emergency dental exam and X-ray", 290)
BRIDGE = line("Temporary bridge", 1060)


def referred(client, claim_id="CLM-1010", **changes):
    start(client, claim_id)
    reply = decide(client, claim_id, "refer", 0, **changes)
    assert reply.status_code == 200, reply.text


def decline(**more):
    return {
        "decision": "decline",
        "covered": None,
        "section": SECTION,
        "reason": WHY,
        **more,
    }


def approve(*lines, paid_by_others=0, benefit="emergency_medical", **more):
    covered = {
        "benefit": benefit,
        "lines": list(lines),
        "paid_by_others": paid_by_others,
    }
    return decline(decision="approve", covered=covered, **more)


def check(client, asked, headers=DANA):
    return client.post(f"{CLAIM}/settlement/check", json=asked, headers=headers)


def settle(client, asked, payout, headers=DANA):
    sent = {**asked, "payout": payout}
    return client.post(f"{CLAIM}/settlement", json=sent, headers=headers)


def paid():
    with db.session() as database:
        return list(database.execute(select(db.payments.c.amount)).scalars())


@pytest.mark.parametrize(
    ("headers", "who"),
    [(DANA, "Dana Whitfield"), (MARCUS, "Marcus Oyelaran")],
)
def test_any_handler_can_decline_a_referral(client, told, headers, who):
    referred(client)
    before = client.get(CLAIM).json()
    card = check(client, decline(), headers).json()
    assert card == {
        "claim_id": "CLM-1010",
        "customer_name": card["customer_name"],
        "amount": 0,
        "reason": WHY,
        "decision": "decline",
        "section": SECTION,
        "calculation": None,
    }
    assert client.get(CLAIM).json() == before

    claim = settle(client, decline(), 0, headers).json()
    assert client.get(CLAIM).json() == claim
    decision = claim["decision"]
    assert (decision["decision"], decision["payout"]) == ("decline", 0)
    assert (decision["reason"], decision["section"]) == (WHY, SECTION)
    assert decision["decided_by"].startswith(f"{who}, ")
    assert (claim["payment"], claim["sign_off"], paid()) == (None, None, [])
    kept = claim["amendment"]
    assert (kept["decision"], kept["calculation"]) == (before["decision"], None)
    assert kept["amended_by"] == who
    # The agent's work had ended, so it isn't told.
    assert told == []
    steps = client.get(f"{CLAIM}/steps", headers=DANA).json()
    said = f"{who} declined the claim: {WHY}"
    assert (steps[-1]["kind"], steps[-1]["content"]) == ("amended", said)
    queue = client.get("/api/claims", headers=DANA).json()
    (row,) = [each for each in queue if each["claim_id"] == "CLM-1010"]
    assert row["decision"] == "decline"


def test_an_approval_follows_the_payout_rules(client):
    referred(client)
    asked = approve(EXAM, paid_by_others=40)
    card = check(client, asked, MARCUS).json()
    assert (card["decision"], card["amount"]) == ("approve", 200)
    assert card["calculation"] == {
        "lines": [
            {"step": "Emergency dental exam and X-ray", "amount": 290},
            {"step": "Less what others have paid or refunded", "amount": -40},
            {"step": "Less the deductible", "amount": -50},
        ],
        "payout": 200,
    }
    claim = settle(client, asked, 200, MARCUS).json()
    assert client.get(CLAIM).json() == claim
    assert claim["decision"]["calculation"] == card["calculation"]
    assert claim["payment"]["amount"] == 200
    assert claim["payment"]["signed_off_by"] == claim["sign_off"]["handler_id"]
    assert claim["to_amend"] is None
    assert paid() == [200]


def test_over_the_limit_takes_a_senior_handler(client):
    referred(client)
    asked = approve(EXAM, BRIDGE)
    for reply in (check(client, asked, MARCUS), settle(client, asked, 1300, MARCUS)):
        assert reply.status_code == 403
        assert "Marcus Oyelaran can't approve payouts over" in reply.json()["detail"]
    assert paid() == []
    assert settle(client, asked, 1300).json()["payment"]["amount"] == 1300
    over = client.get("/api/payouts-over-limit", headers=DANA).json()
    assert over == {"paid": 1, "signed_off": 1}


def test_the_agents_calculation_is_kept_if_it_had_made_one(client):
    start(client, "CLM-1010")
    calculated("CLM-1010", 1300)
    decide(client, "CLM-1010", "refer", 0)
    claim = settle(client, decline(), 0).json()
    assert claim["amendment"]["calculation"]["payout"] == 1300
    assert claim["to_amend"] is None


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        (approve(EXAM, line("A crown", 1061)), "more than the $1,350.00 claimed"),
        (approve(), "Nothing would be left to pay"),
        (approve(EXAM, paid_by_others=290), "Nothing would be left to pay"),
        (decline(decision="approve"), "needs what is covered"),
        ({**approve(EXAM), "decision": "decline"}, "covers nothing"),
    ],
)
def test_what_a_decision_cant_be(client, asked, why):
    referred(client)
    reply = check(client, asked)
    assert (reply.status_code, why in reply.json()["detail"]) == (422, True)
    assert settle(client, asked, 0).status_code == 422
    assert client.get(CLAIM).json()["decision"]["decision"] == "refer"


@pytest.mark.parametrize("missing", ["reason", "section"])
def test_a_reason_and_a_section_are_needed(client, missing):
    referred(client)
    assert check(client, decline(**{missing: "  "})).status_code == 422


def test_the_payout_must_be_the_one_confirmed(client):
    referred(client)
    for asked, told in ((approve(EXAM), 290), (decline(), 100)):
        reply = settle(client, asked, told)
        assert reply.status_code == 409
        assert "Look at it again" in reply.json()["detail"]
    assert paid() == []


def test_only_a_referral_can_be_decided(client):
    assert check(client, decline()).status_code == 409
    start(client, "CLM-1010")
    assert check(client, decline()).status_code == 409
    # Held for a sign-off, which has its own ways to settle it.
    decide(client, "CLM-1010", "approve", 1300)
    assert check(client, decline()).status_code == 409


def test_a_claim_is_decided_once(client):
    referred(client)
    assert settle(client, decline(), 0).status_code == 200
    assert settle(client, decline(), 0).status_code == 409
    assert settle(client, approve(EXAM), 240).status_code == 409
    assert paid() == []


def test_two_decisions_at_once_let_one_through(client, monkeypatch):
    referred(client)
    path = f"{CLAIM}/settlement"
    replies = at_once(
        client,
        monkeypatch,
        (path, {"json": decline(payout=0), "headers": MARCUS}),
        (path, {"json": approve(EXAM, payout=240), "headers": DANA}),
    )
    assert sorted(reply.status_code for reply in replies) == [200, 409]
    kind = client.get(CLAIM).json()["decision"]["decision"]
    assert paid() == ([240] if kind == "approve" else [])


def test_an_evaluations_copy_is_nobodys_to_decide(client):
    run = dispatch(client, kind="evaluation", claim_set="evaluation", tiny=True).json()
    copy = client.get(f"/api/runs/{run['run_id']}/claims").json()[0]
    referred(client, copy)
    path = f"/api/claims/{copy}/settlement/check"
    reply = client.post(path, json=decline(), headers=DANA)
    assert reply.status_code == 409
    assert "copy made for an evaluation" in reply.json()["detail"]
