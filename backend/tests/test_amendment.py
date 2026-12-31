"""A senior handler lowering or leaving out lines of a calculation, which pays it."""

from sqlalchemy import insert, select

from backend import db
from backend.models import Calculation
from backend.payout import amend, amendable_lines
from backend.tests.decisions import body, decide
from backend.tests.test_runs import start
from backend.tests.test_send_back import send_back
from backend.tests.test_write import at_once
from backend.tests.tokens import DANA, MARCUS

CLAIM = "/api/claims/CLM-1011"
WHY = "The shoes aren't covered, as I agreed with the customer."
SHOES = 2


def line(description, amount, kind="item"):
    return {
        "description": description,
        "amount": amount,
        "quantity": 1,
        "kind": kind,
        "nights": 0,
        "hours": 0,
    }


def worked_out(client):
    """The agent's calculation for the suitcase lost on the way to Lake Como, which
    pays $1,150."""
    lines = [
        line("Suitcase", 260),
        line("Dress shoes", 230),
        line("Suit", 480),
        line("Camera and lens", 520, "electronics"),
        line("Dress shirts", 230),
        line("More shirts", 110),
        line("Cufflinks", 120),
    ]
    asked = {"benefit": "baggage", "lines": lines, "paid_by_others": 350}
    reply = client.post(f"{CLAIM}/payout", json=asked)
    assert reply.json()["payout"] == 1150, reply.text


def held(client):
    start(client, "CLM-1011")
    worked_out(client)
    assert decide(client, "CLM-1011", "approve", 1150).status_code == 200


def referred(client):
    """As it went live: Dana sends the approval back, and the agent refers it."""
    held(client)
    send_back(client, claim_id="CLM-1011")
    reply = client.post(f"{CLAIM}/take", json={"run_id": None, "resuming": False})
    assert reply.status_code == 200
    assert decide(client, "CLM-1011", "refer", 0).status_code == 200


def asked(*changes, reason=WHY, **more):
    listed = [{"line": number, "amount": amount} for number, amount in changes]
    return {"changes": listed, "reason": reason, **more}


def check(client, *changes, headers=DANA, **more):
    path = f"{CLAIM}/amendment/check"
    return client.post(path, json=asked(*changes, **more), headers=headers)


def approve(client, payout, *changes, headers=DANA):
    sent = asked(*changes, payout=payout)
    return client.post(f"{CLAIM}/amendment", json=sent, headers=headers)


def paid():
    p = db.payments
    with db.session() as database:
        rows = database.execute(select(p.c.claim_id, p.c.amount))
        return [tuple(row) for row in rows]


def test_a_line_left_out_of_a_held_payout(client, told):
    held(client)
    before = client.get(CLAIM).json()
    assert before["amendment"] is None
    assert before["to_amend"]["payout"] == 1150
    assert before["to_amend"]["lines"][1] == {
        "line": SHOES,
        "step": "Dress shoes",
        "amount": 230,
    }
    # The deductions follow from the rest, so they aren't there to change.
    assert len(before["to_amend"]["lines"]) == 7

    card = check(client, (SHOES, 0)).json()
    assert (card["claim_id"], card["reason"]) == ("CLM-1011", WHY)
    assert card["customer_name"] == "Owen Gallagher"
    assert (card["was"], card["amount"]) == (1150, 920)
    assert card["changes"] == [{"step": "Dress shoes", "was": 230, "now": 0}]
    assert client.get(CLAIM).json() == before

    claim = approve(client, 920, (SHOES, 0)).json()
    assert client.get(CLAIM).json() == claim
    assert (claim["status"], claim["to_amend"]) == ("decided", None)
    assert claim["payment"]["amount"] == 920
    assert claim["payment"]["signed_off_by"] == "HND-01"
    assert claim["sign_off"]["handler_id"] == "HND-01"
    decision = claim["decision"]
    assert (decision["decision"], decision["payout"]) == ("approve", 920)
    assert decision["decided_by"] == "Dana Whitfield, Senior Claims Handler"
    assert decision["reason"] == WHY
    shown = {
        entry["step"]: entry["amount"] for entry in decision["calculation"]["lines"]
    }
    assert shown["Dress shoes, $230.00 left out"] == 0
    assert shown["Less what others have paid or refunded"] == -350
    assert shown["Less the deductible"] == -50
    kept = claim["amendment"]
    assert kept["decision"] == before["decision"]
    assert kept["calculation"] == before["decision"]["calculation"]
    assert kept["amended_by"] == "Dana Whitfield"
    # The agent's graph was waiting, and ends.
    assert told == ["CLM-1011"]
    steps = client.get(f"{CLAIM}/steps", headers=DANA).json()
    assert (steps[-1]["kind"], steps[-1]["content"]) == (
        "amended",
        f"Dana Whitfield approved $920.00, from a calculation of $1,150.00: {WHY}",
    )


def test_a_claim_the_agent_referred_after_a_send_back(client, told):
    referred(client)
    claim = client.get(CLAIM).json()
    assert (claim["decision"]["decision"], claim["status"]) == ("refer", "decided")
    assert claim["to_amend"]["payout"] == 1150
    told.clear()
    claim = approve(client, 920, (SHOES, 0)).json()
    assert (claim["decision"]["decision"], claim["payment"]["amount"]) == (
        "approve",
        920,
    )
    assert claim["amendment"]["decision"]["decision"] == "refer"
    assert claim["amendment"]["calculation"]["payout"] == 1150
    # The agent's work on it had ended.
    assert told == []


def test_a_referral_can_be_approved_as_it_was_worked_out(client):
    referred(client)
    assert check(client).json()["changes"] == []
    claim = approve(client, 1150).json()
    assert claim["payment"]["amount"] == 1150
    over = client.get("/api/payouts-over-limit", headers=DANA).json()
    assert over == {"paid": 1, "signed_off": 1}


def test_a_calculation_made_after_the_send_back_comes_first(client):
    held(client)
    send_back(client, claim_id="CLM-1011")
    client.post(f"{CLAIM}/take", json={"run_id": None, "resuming": False})
    asked_for = {"benefit": "baggage", "lines": [line("Suitcase", 260)]}
    client.post(f"{CLAIM}/payout", json={**asked_for, "paid_by_others": 0})
    decide(client, "CLM-1011", "refer", 0)
    assert client.get(CLAIM).json()["to_amend"]["payout"] == 210


def test_only_a_senior_handler_may(client):
    held(client)
    for reply in (
        check(client, (SHOES, 0), headers=MARCUS),
        approve(client, 920, (SHOES, 0), headers=MARCUS),
    ):
        assert reply.status_code == 403
        assert reply.json()["detail"] == "Marcus Oyelaran can't amend payouts"
    assert paid() == []


def test_what_an_amendment_cant_be(client):
    held(client)
    for changes, why in (
        ([(SHOES, 231)], "only lower a line. Line 2 is $230.00"),
        ([(9, 0)], "has no line 9"),
        ([(0, 0)], "has no line 0"),
        ([(1, 0), (1, 5)], "each line once"),
        ([], "Sign the claim off instead"),
        ([(SHOES, 230)], "Sign the claim off instead"),
        ([(n, 0) for n in range(1, 8)], "Nothing would be left"),
    ):
        reply = check(client, *changes)
        assert (reply.status_code, why in reply.json()["detail"]) == (422, True)
    assert check(client, (SHOES, -1)).status_code == 422
    assert check(client, (SHOES, 0), reason="  ").status_code == 422
    assert paid() == []


def test_the_payout_must_be_the_one_confirmed(client):
    held(client)
    reply = approve(client, 900, (SHOES, 0))
    assert reply.status_code == 409
    assert "would now pay $920.00, not $900.00" in reply.json()["detail"]
    assert (paid(), client.get(CLAIM).json()["status"]) == ([], "awaiting_signoff")


def test_claims_with_nothing_to_amend(client):
    assert client.get(CLAIM).json()["to_amend"] is None
    assert check(client, (1, 0)).status_code == 409
    start(client, "CLM-1011")
    assert check(client, (1, 0)).status_code == 409
    # Referred before anything was worked out.
    assert decide(client, "CLM-1011", "refer", 0).status_code == 200
    assert check(client).status_code == 409


def test_a_declined_claim_isnt_amended(client):
    start(client, "CLM-1011")
    worked_out(client)
    reply = client.post(f"{CLAIM}/decision", json=body("decline", 0))
    assert reply.json()["to_amend"] is None


def test_a_paid_claim_isnt_amended_again(client):
    held(client)
    approve(client, 920, (SHOES, 0))
    assert approve(client, 920, (SHOES, 0)).status_code == 409
    assert paid() == [("CLM-1011", 920)]


def test_two_amendments_of_a_referral_at_once_pay_once(client, monkeypatch):
    referred(client)
    path = f"{CLAIM}/amendment"
    less, full = asked((SHOES, 0), payout=920), asked(payout=1150)
    replies = at_once(
        client,
        monkeypatch,
        (path, {"json": less, "headers": DANA}),
        (path, {"json": full, "headers": DANA}),
    )
    assert sorted(reply.status_code for reply in replies) == [200, 409]
    assert len(paid()) == 1


def test_an_amendment_already_kept_is_refused(client):
    """The second of two at once on Postgres, which waits for the first's row."""
    referred(client)
    row = {"decision": {}, "calculation": {}, "amended_at": db.now()}
    c, d = db.amendments, client.get(CLAIM).json()["decision"]
    row["decision"], row["calculation"] = d, {"lines": [], "payout": 1}
    with db.session() as database:
        database.execute(
            insert(c).values(claim_id="CLM-1011", amended_by="HND-01", **row)
        )
    reply = approve(client, 920, (SHOES, 0))
    assert (reply.status_code, paid()) == (409, [])


def calculated(*lines, payout):
    steps = [{"step": said, "amount": amount} for said, amount in lines]
    return Calculation.model_validate({"lines": steps, "payout": payout})


def test_the_maximum_still_holds():
    over = "Less the amount over the maximum of $1,500"
    full = calculated(("A", 1200), ("B", 900), (over, -600), payout=1500)
    assert [entry.step for entry in amendable_lines(full)] == ["A", "B"]
    less = amend(full, {2: 500})
    assert less.payout == 1500
    assert [entry.amount for entry in less.lines] == [1200, 500, -200]
    assert less.lines[1].step == "B, lowered from $900.00"
    under = amend(full, {2: 0})
    assert under.payout == 1200
    assert [entry.step for entry in under.lines] == ["A", "B, $900.00 left out"]


def test_deductions_never_take_a_payout_below_zero():
    small = calculated(("A", 300), ("B", 40), ("Less the deductible", -50), payout=290)
    assert amend(small, {1: 0}).payout == 0
