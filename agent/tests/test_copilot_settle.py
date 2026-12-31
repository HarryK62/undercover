"""The Copilot recording a handler's decision on a claim the agent referred."""

import pytest

from agent import copilot, copilot_tools, harness
from agent.tests.handlers import Talk, result, results, says
from agent.tests.test_copilot import failing, paid
from backend.tests.test_settlement import BRIDGE, EXAM, SECTION, WHY, referred
from backend.tests.tokens import DANA, MARCUS

CLAIM = "CLM-1010"
DECLINE = ("decline_claim", {"claim_id": CLAIM, "section": SECTION, "reason": WHY})


def approve(*lines, **changes):
    args = {
        "claim_id": CLAIM,
        "benefit": "emergency_medical",
        "lines": list(lines),
        "paid_by_others": 0,
        "section": "7. Emergency Medical",
        "reason": "The exam was needed.",
    }
    return ("approve_claim", {**args, **changes})


def decision(client):
    return client.get(f"/api/claims/{CLAIM}", headers=DANA).json()["decision"]


def test_a_decline_waits_for_the_handler(api_client):
    referred(api_client)
    talk = Talk(api_client, MARCUS)
    talk.ask("Decline it, they had been drinking", says(DECLINE))
    card = talk.turn()["confirmation"]
    assert (card["decision"], card["amount"]) == ("decline", 0)
    assert (card["section"], card["reason"]) == (SECTION, WHY)
    assert decision(api_client)["decision"] == "refer"

    llm = says("Declined.")
    talk.answer(True, llm)
    assert results(llm) == ["Declined CLM-1010. Nothing was paid."]
    made = decision(api_client)
    assert (made["decision"], made["reason"]) == ("decline", WHY)
    assert paid(api_client, CLAIM) is None
    ((tool, about, state),) = talk.cards()
    assert (tool, state) == ("decline_claim", "done")
    assert about.startswith(f"CLM-1010, {SECTION}, The customer")


def test_an_approval_shows_its_calculation_and_pays_once(api_client):
    referred(api_client)
    talk = Talk(api_client, MARCUS)
    talk.ask("Pay the exam only", says(approve(EXAM)))
    card = talk.turn()["confirmation"]
    assert (card["decision"], card["amount"]) == ("approve", 240)
    assert [each["amount"] for each in card["calculation"]["lines"]] == [290, -50]
    assert paid(api_client, CLAIM) is None

    llm = says("Paid.")
    talk.answer(True, llm)
    assert results(llm) == ["Approved CLM-1010 and paid $240.00."]
    assert paid(api_client, CLAIM) == 240
    assert talk.cards()[0][1].startswith("CLM-1010, emergency medical, 1 line, $0.00")


@pytest.mark.parametrize("call", [DECLINE, approve(EXAM)])
def test_a_cancel_leaves_the_claim_referred(api_client, call):
    referred(api_client)
    talk = Talk(api_client)
    talk.ask("Settle it", says(call))
    llm = says("I haven't.")
    talk.answer(False, llm)
    assert results(llm) == [copilot.CANCELLED]
    assert decision(api_client)["decision"] == "refer"


def test_a_claim_decided_meanwhile_isnt_decided_again(api_client):
    referred(api_client)
    talk = Talk(api_client)
    talk.ask("Pay the exam", says(approve(EXAM)))
    other = Talk(api_client, MARCUS)
    other.ask("Decline it", says(DECLINE))
    other.answer(True, says("Declined."))
    llm = says("Someone else has decided it.")
    talk.answer(True, llm)
    assert results(llm) == ["Claim CLM-1010 isn't referred to a handler"]
    assert paid(api_client, CLAIM) is None


@pytest.mark.parametrize(
    ("call", "why"),
    [
        (approve(EXAM, BRIDGE), "can't approve payouts over the limit"),
        (approve(EXAM, reason=None), "reason"),
        (approve(EXAM, lines=None), "lines"),
        (("decline_claim", {"claim_id": CLAIM, "reason": WHY}), "section"),
    ],
)
def test_a_decision_that_wont_do_gets_no_card(api_client, call, why):
    referred(api_client)
    talk = Talk(api_client, MARCUS)
    llm = says(call, "It can't be done.")
    talk.ask("Settle it", llm)
    assert why in results(llm)[0]
    assert (talk.turn()["confirmation"], talk.cards()[0][2]) == (None, "refused")


def test_a_decision_is_never_tried_again(api_client, monkeypatch):
    referred(api_client)
    tries = failing(monkeypatch, "settle_claim", 1)
    talk = Talk(api_client)
    talk.ask("Decline it", says(DECLINE))
    llm = says("I can't tell.")
    talk.answer(True, llm)
    assert len(tries) == 1
    assert "may or may not have gone through" in results(llm)[0]


def test_a_flagged_claims_story_stays_hidden_once_it_is_decided(api_client):
    """Its text may hold an instruction for a model, whoever has decided it since."""
    referred(api_client, decided_by=harness.CHECK, section=harness.CHECK)
    talk = Talk(api_client)
    talk.ask("Decline it", says(DECLINE))
    talk.answer(True, says("Declined."))
    llm = says(("get_claim", {"claim_id": CLAIM}), "It was declined.")
    talk.ask("What happened?", llm)
    seen = result(llm)
    assert seen["decision"]["decision"] == "decline"
    assert seen["withheld"] == copilot_tools.WITHHELD
    assert not {"story", "documents"} & set(seen)
