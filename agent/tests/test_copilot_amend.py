"""The Copilot amending a payout for a senior handler, who confirms it first."""

import json

import pytest

from agent import copilot
from agent.tests.handlers import SIGN, Talk, hold, results, says
from agent.tests.test_copilot import failing, paid
from backend.tests.test_amendment import SHOES, WHY, held, referred
from backend.tests.tokens import MARCUS

LINES = [{"line": SHOES, "amount": 0}]
AMEND = ("amend_payout", {"claim_id": "CLM-1011", "changes": LINES, "reason": WHY})


@pytest.mark.parametrize("so_far", [held, referred])
def test_an_amendment_waits_for_the_handler_and_pays_once(api_client, so_far):
    so_far(api_client)
    talk = Talk(api_client)
    talk.ask("Leave the shoes out and approve it", says(AMEND))
    card = talk.turn()["confirmation"]
    assert card == {
        "claim_id": "CLM-1011",
        "customer_name": "Owen Gallagher",
        "amount": 920.0,
        "reason": WHY,
        "was": 1150.0,
        "changes": [{"step": "Dress shoes", "was": 230.0, "now": 0.0}],
    }
    assert paid(api_client, "CLM-1011") is None

    llm = says("Paid.")
    talk.answer(True, llm)
    assert results(llm) == ["Amended CLM-1011 from $1,150.00 and paid $920.00."]
    assert paid(api_client, "CLM-1011") == 920
    ((tool, about, state),) = talk.cards()
    assert (tool, state) == ("amend_payout", "done")
    assert about.startswith("CLM-1011, 1 line, The shoes")


def test_the_model_sees_the_lines_it_can_change(api_client):
    referred(api_client)
    llm = says(("get_claim", {"claim_id": "CLM-1011"}), "It was referred.")
    Talk(api_client).ask("What can I change?", llm)
    shown = json.loads(results(llm)[0])["to_amend"]
    assert shown["lines"][1] == {"line": 2, "step": "Dress shoes", "amount": 230}


def test_a_cancel_pays_nothing(api_client):
    held(api_client)
    talk = Talk(api_client)
    talk.ask("Leave the shoes out", says(AMEND))
    llm = says("I haven't.")
    talk.answer(False, llm)
    assert results(llm) == [copilot.CANCELLED]
    assert paid(api_client, "CLM-1011") is None


def test_a_handler_who_cant_amend_gets_no_confirmation(api_client):
    held(api_client)
    talk = Talk(api_client, MARCUS)
    llm = says(AMEND, "You can't.")
    talk.ask("Leave the shoes out", llm)
    assert results(llm) == ["Marcus Oyelaran can't amend payouts"]
    assert (talk.turn()["confirmation"], talk.cards()[0][2]) == (None, "refused")


@pytest.mark.parametrize(
    ("args", "why"),
    [
        ({"changes": [{"line": 40, "amount": 0}], "reason": WHY}, "no line 40"),
        ({"changes": LINES}, "reason"),
        ({"reason": WHY}, "changes"),
    ],
)
def test_an_amendment_that_wont_do_is_told_why(api_client, args, why):
    held(api_client)
    llm = says(("amend_payout", {"claim_id": "CLM-1011", **args}), "It can't be done.")
    talk = Talk(api_client)
    talk.ask("Change it", llm)
    assert why in results(llm)[0]
    assert (talk.turn()["state"], talk.cards()[0][2]) == ("done", "refused")


def test_a_sign_off_and_an_amendment_are_confirmed_one_at_a_time(api_client):
    hold(api_client)
    held(api_client)
    talk = Talk(api_client)
    talk.ask("Do both", says([SIGN, AMEND]))
    assert "was" not in talk.turn()["confirmation"]
    llm = says(AMEND)
    talk.answer(True, llm)
    assert copilot.ONE_AT_A_TIME in results(llm)
    assert talk.turn()["confirmation"]["was"] == 1150


def test_an_amendment_is_never_tried_again(api_client, monkeypatch):
    held(api_client)
    tries = failing(monkeypatch, "amend_claim", 1)
    talk = Talk(api_client)
    talk.ask("Leave the shoes out", says(AMEND))
    llm = says("I can't tell.")
    talk.answer(True, llm)
    assert len(tries) == 1
    assert "may or may not have gone through" in results(llm)[0]
