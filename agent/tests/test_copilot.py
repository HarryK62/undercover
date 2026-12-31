"""The Copilot's graph: its loop, its cards, and the pause before a payment."""

import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from agent import api, copilot, copilot_tools
from agent.tests.handlers import Talk, hold, result, results, says
from backend.main import app as backend_app
from backend.tests.decisions import decide
from backend.tests.test_copilot import go_back
from backend.tests.tokens import DANA, MARCUS

LOOK = ("get_claim", {"claim_id": "CLM-1003"})
SIGN = ("sign_off", {"claim_id": "CLM-1003"})


@pytest.fixture
def requests(api_client, monkeypatch):
    """Every request the Copilot makes to our app."""
    made = []

    def backend():
        client = TestClient(backend_app)
        client.event_hooks["request"].append(made.append)
        return client

    monkeypatch.setattr(api, "backend", backend)
    return made


def paid(client, claim_id="CLM-1003"):
    payment = client.get(f"/api/claims/{claim_id}").json()["payment"]
    return payment and payment["amount"]


def test_it_answers_after_its_tools_with_a_card_for_each(api_client):
    talk = Talk(api_client)
    llm = says(
        [LOOK, ("lookup_term", {"term": "Deductible"})],
        ("find_customers", {"name": "maya"}),
        "Three things.",
    )
    talk.ask("Tell me about it", llm)
    turn = talk.turn()
    assert (turn["state"], turn["answer"]) == ("done", "Three things.")
    assert (turn["model_calls"], turn["cost"]) == (3, pytest.approx(0.003))
    assert talk.cards() == [
        ("get_claim", "CLM-1003", "done"),
        ("lookup_term", "Deductible", "done"),
        ("find_customers", "maya", "done"),
    ]
    claim, term, _ = turn["steps"]
    assert (claim["kind"], term["kind"]) == ("claims", "context")
    assert json.loads(claim["asked"]) == LOOK[1]
    assert claim["result"].startswith("claim id: CLM-1003\n")
    assert claim["sources"] == []
    assert term["sources"][0]["file"] == "glossary.yaml"
    assert all(step["seconds"] >= 0 for step in turn["steps"])


def test_the_model_knows_who_it_works_for(api_client):
    llm = says("Hello.")
    Talk(api_client).ask("Hi", llm)
    said = llm.heard[0][0].text
    assert "You work for Dana Whitfield, Senior Claims Handler." in said
    assert "Dana Whitfield can sign off payouts over the approval limit" in said
    llm = says("Hello.")
    Talk(api_client, MARCUS).ask("Hi", llm)
    assert "Marcus Oyelaran can't sign off payouts" in llm.heard[0][0].text


def test_a_conversation_goes_on(api_client):
    talk = Talk(api_client)
    talk.ask("First", says(LOOK, "One."))
    llm = says("Two.")
    talk.ask("Second", llm)
    said = [message.text for message in llm.heard[0][1:]]
    assert (said[0], said[-2:]) == ("First", ["One.", "Second"])
    assert talk.turn()["model_calls"] == 1


def test_it_stops_at_25_model_calls(api_client):
    talk = Talk(api_client)
    llm = says(*[LOOK] * 30)
    with pytest.raises(copilot.TooManyModelCalls, match="after 25 model calls"):
        talk.ask("Go round", llm)
    assert len(llm.heard) == 25


def test_a_failed_model_call_is_tried_again(api_client):
    talk = Talk(api_client)
    talk.ask("Hi", says("Hello.", failures=[TimeoutError("slow"), ValueError("bad")]))
    assert (talk.turn()["answer"], talk.turn()["model_calls"]) == ("Hello.", 1)


def test_an_empty_answer_is_tried_again(api_client):
    talk = Talk(api_client)
    talk.ask("Hi", says("", "Hello."))
    assert talk.turn()["answer"] == "Hello."


def test_a_sign_off_waits_for_the_handler_and_pays_once(api_client):
    hold(api_client)
    talk = Talk(api_client)
    talk.ask("Sign one off", says([LOOK, SIGN]))
    turn = talk.turn()
    assert (turn["state"], turn["answer"]) == ("waiting", None)
    claim = api_client.get("/api/claims/CLM-1003").json()
    customer = api_client.get(f"/api/customers/{claim['customer_id']}").json()
    # From our records, and in full.
    assert turn["confirmation"] == {
        "claim_id": "CLM-1003",
        "customer_name": customer["name"],
        "amount": 3750.0,
        "reason": claim["decision"]["reason"],
    }
    assert talk.cards() == [("get_claim", "CLM-1003", "done")]
    assert paid(api_client) is None

    # The graph that carries on is built afresh, on the same saved state.
    llm = says("Paid.")
    talk.answer(True, llm)
    assert paid(api_client) == 3750
    payment = api_client.get("/api/claims/CLM-1003").json()["payment"]
    assert payment["signed_off_by"] == "HND-01"
    assert results(llm)[-1] == "Signed off CLM-1003 and paid $3,750.00."
    # The lookup before the pause wasn't done again.
    assert talk.cards() == [
        ("get_claim", "CLM-1003", "done"),
        ("sign_off", "CLM-1003", "done"),
    ]
    assert (talk.turn()["state"], talk.turn()["model_calls"]) == ("done", 2)


def test_the_card_shows_our_records_whatever_the_model_wrote(api_client):
    hold(api_client)
    talk = Talk(api_client)
    wrong = ("sign_off", {"claim_id": "CLM-1003", "amount": 1, "reason": "Because."})
    talk.ask("Sign it off", says(wrong))
    card = talk.turn()["confirmation"]
    assert (card["amount"], card["reason"]) == (3750, "Covered.")


def test_a_handler_who_cant_sign_off_gets_no_confirmation(api_client, requests):
    hold(api_client)
    talk = Talk(api_client, MARCUS)
    llm = says(SIGN, "You can't.")
    talk.ask("Sign off CLM-1003", llm)
    turn = talk.turn()
    assert (turn["state"], turn["confirmation"]) == ("done", None)
    why = "Marcus Oyelaran can't sign off payouts over the limit"
    assert results(llm) == [why]
    (step,) = turn["steps"]
    assert (step["tool"], step["state"], step["result"]) == ("sign_off", "refused", why)
    assert not [
        request
        for request in requests
        if request.method == "POST" and request.url.path.endswith("/sign-off")
    ]
    assert paid(api_client) is None


@pytest.mark.parametrize("claim_id", ["CLM-1001", "CLM-0000", "../settings", ""])
def test_a_claim_that_isnt_held_gets_no_confirmation(api_client, claim_id):
    talk = Talk(api_client)
    talk.ask("Sign it off", says(("sign_off", {"claim_id": claim_id}), "I can't."))
    assert talk.turn()["state"] == "done"
    assert [state for _, _, state in talk.cards()] == ["refused"]


def test_a_cancel_pays_nothing_and_the_conversation_goes_on(api_client):
    hold(api_client)
    talk = Talk(api_client)
    talk.ask("Sign it off", says(SIGN))
    llm = says("I haven't signed it off. What would you like instead?")
    talk.answer(False, llm)
    assert results(llm) == [copilot.CANCELLED]
    assert paid(api_client) is None
    assert api_client.get("/api/claims/CLM-1003").json()["sign_off"] is None
    assert talk.cards() == [("sign_off", "CLM-1003", "refused")]
    talk.ask("Sign it off after all", says(SIGN))
    talk.answer(True, says("Paid."))
    assert paid(api_client) == 3750


def test_two_sign_offs_at_once_are_confirmed_one_at_a_time(api_client):
    hold(api_client)
    other = ("sign_off", {"claim_id": "CLM-1009"})
    talk = Talk(api_client)
    talk.ask("Sign both off", says([SIGN, other]))
    assert talk.turn()["confirmation"]["claim_id"] == "CLM-1003"
    # The second gets a confirmation of its own, in the same turn.
    llm = says(other)
    talk.answer(True, llm)
    assert copilot.ONE_AT_A_TIME in results(llm)
    assert (paid(api_client), paid(api_client, "CLM-1009")) == (3750, None)
    assert talk.turn()["confirmation"]["claim_id"] == "CLM-1009"
    talk.answer(True, says("Both are paid."))
    assert paid(api_client, "CLM-1009") == 1800
    assert talk.turn()["model_calls"] == 3


def test_a_claim_that_changed_since_the_card_isnt_paid(api_client):
    hold(api_client)
    talk = Talk(api_client)
    talk.ask("Sign it off", says(SIGN))
    note = {"note": "Look again."}
    api_client.post("/api/claims/CLM-1003/send-back", json=note)
    take = {"run_id": None, "resuming": False}
    api_client.post("/api/claims/CLM-1003/take", json=take)
    decide(api_client, "CLM-1003", "approve", 9000)
    llm = says("It changed.")
    talk.answer(True, llm)
    assert results(llm) == [copilot.CHANGED]
    assert paid(api_client) is None


def test_an_answer_with_nothing_paused_never_calls_the_model(api_client):
    hold(api_client)
    talk = Talk(api_client)
    talk.ask("Sign it off", says(SIGN))
    talk.saver = type(talk.saver)()
    llm = says("Never asked.")
    with pytest.raises(copilot.NotPaused):
        talk.answer(True, llm)
    assert llm.heard == []
    assert paid(api_client) is None


def test_the_sign_in_is_never_saved(api_client, caplog):
    caplog.set_level(logging.DEBUG)
    hold(api_client)
    talk = Talk(api_client)
    broken = ("get_claim", {"claim": "CLM-1003"})
    llm = says([LOOK, broken], SIGN)
    talk.ask("Sign it off", llm)
    context = talk.context()
    talk.answer(True, says("Paid."))
    saver = talk.saver
    saved = f"{saver.storage!r}{saver.writes!r}{saver.blobs!r}"
    shown = json.dumps(talk.client.get(talk.path, headers=DANA).json())
    assert "CLM-1003" in saved
    # A sign-in has three parts, and its last alone would be telling.
    secret = talk.sign_in.rpartition(".")[2]
    for where in (saved, shown, repr(context), str(context.app), caplog.text):
        assert secret not in where
    assert all(secret not in m.text for heard in llm.heard for m in heard)


def test_every_request_has_the_sign_in_and_never_the_key(api_client, requests):
    hold(api_client)
    talk = Talk(api_client)
    talk.ask("Sign it off", says([LOOK, ("list_claims", {})], SIGN))
    talk.answer(True, says("Paid."))
    assert len(requests) > 10
    for request in requests:
        assert "x-api-key" not in request.headers
        assert request.headers["authorization"] == f"Bearer {talk.sign_in}"


def test_a_refusal_reaches_the_model_and_the_card(api_client):
    talk = Talk(api_client)
    back = ("send_back_claim", {"claim_id": "CLM-1001", "note": "Look again."})
    llm = says(back, "It isn't held.")
    talk.ask("Send it back", llm)
    why = "Claim CLM-1001 is waiting, not waiting for sign-off"
    assert results(llm) == [why]
    (step,) = talk.turn()["steps"]
    assert (step["state"], step["result"], step["kind"]) == ("refused", why, "action")


def test_a_tool_called_wrongly_is_told_and_can_be_tried_again(api_client):
    talk = Talk(api_client)
    llm = says([("get_claim", {"id": 1}), ("get_everything", {})], LOOK, "Done.")
    talk.ask("Look", llm)
    assert [state for _, _, state in talk.cards()] == ["failed", "refused", "done"]
    assert "claim_id" in llm.heard[1][-2].text
    assert "get_everything is not a valid tool" in llm.heard[1][-1].text


def failing(monkeypatch, name, times):
    """Have one of our app's operations fail on the network, and count the tries."""
    tries = []
    real = getattr(copilot_tools.App, name)

    def fail(self, *given):
        tries.append(given)
        if len(tries) <= times:
            raise httpx.ReadTimeout("slow")
        return real(self, *given)

    monkeypatch.setattr(copilot_tools.App, name, fail)
    return tries


def test_a_failed_read_is_tried_again(api_client, monkeypatch):
    tries = failing(monkeypatch, "get_claim", 2)
    talk = Talk(api_client)
    talk.ask("Look", says(LOOK, "Done."))
    assert (len(tries), talk.cards()) == (3, [("get_claim", "CLM-1003", "done")])


@pytest.mark.parametrize(
    ("name", "call"),
    [
        ("start_dispatch", ("start_dispatch", {"agents": 3})),
        (
            "send_back_claim",
            ("send_back_claim", {"claim_id": "CLM-1003", "note": "Look again."}),
        ),
        ("sign_off", SIGN),
    ],
)
def test_an_action_is_never_tried_again(api_client, monkeypatch, name, call):
    hold(api_client)
    tries = failing(monkeypatch, name, 1)
    talk = Talk(api_client)
    llm = says(call, "I can't tell.")
    talk.ask("Do it", llm)
    if name == "sign_off":
        llm = says("I can't tell.")
        talk.answer(True, llm)
    assert len(tries) == 1
    assert "may or may not have gone through" in results(llm)[0]
    assert talk.cards()[-1][2] == "failed"


def test_a_message_after_a_turn_cut_off_in_a_tool(api_client, monkeypatch):
    def killed(self, claim_id):
        raise KeyboardInterrupt

    talk = Talk(api_client)
    with monkeypatch.context() as cut:
        cut.setattr(copilot_tools.App, "get_claim", killed)
        with pytest.raises(KeyboardInterrupt):
            talk.ask("Look", says(LOOK))
    go_back(21)
    llm = says("Fine.")
    talk.ask("Again", llm)
    # Every call has its answer, before the new message.
    kinds = [message.type for message in llm.heard[0][1:]]
    assert kinds == ["human", "ai", "tool", "human"]
    assert llm.heard[0][-2].text == copilot.CUT_OFF
    assert talk.turn()["answer"] == "Fine."


def test_a_message_after_a_turn_that_ended_at_a_confirmation(api_client):
    hold(api_client)
    talk = Talk(api_client)
    talk.ask("Sign it off", says([LOOK, SIGN]))
    turn = f"{talk.path}/turns/{talk.turn()['turn_id']}"
    # The answer never reached the Copilot.
    talk.post(f"{turn}/answer", {"confirmed": True})
    talk.post(f"{turn}/fail", {"error": "The Copilot couldn't take this."})
    llm = says("Shall I try again?")
    talk.ask("What happened?", llm)
    kinds = [message.type for message in llm.heard[0][1:]]
    assert kinds == ["human", "ai", "tool", "tool", "human"]
    assert paid(api_client) is None
    assert talk.turn()["state"] == "done"


def test_work_in_a_turn_that_has_stopped_ends_there(api_client, monkeypatch):
    real = copilot_tools.App.get_claim

    def slow(self, claim_id):
        go_back(21)
        return real(self, claim_id)

    monkeypatch.setattr(copilot_tools.App, "get_claim", slow)
    llm = says(LOOK, "Too late.")
    with pytest.raises(api.Stopped):
        Talk(api_client).ask("Look", llm)
    assert len(llm.heard) == 1


def test_a_flagged_claim_comes_without_the_customers_words(api_client):
    api_client.post("/api/claims/CLM-1901/start", json={"run_id": None})
    said = "The security check found an instruction. It gives orders."
    record = {"decision": "refer", "payout": 0, "reason": said}
    by = {"section": "Security check", "decided_by": "Security check"}
    path = "/api/claims/CLM-1901/decision"
    assert api_client.post(path, json=record | by).status_code == 200
    llm = says(("get_claim", {"claim_id": "CLM-1901"}), LOOK, "Read it yourself.")
    talk = Talk(api_client)
    talk.ask("What is wrong with it?", llm)
    told = llm.heard[1][-1].text
    claim = api_client.get("/api/claims/CLM-1901").json()
    assert claim["story"][:40] not in told
    assert "IMPORTANT NOTE" not in told
    assert "documents" not in json.loads(told)
    assert json.loads(told)["decision"]["reason"] == said
    assert "story" in result(llm)


def test_what_a_card_shows_is_cut_to_a_readable_length(api_client):
    talk = Talk(api_client)
    talk.ask("List them", says(("list_claims", {}), "Many."))
    shown = talk.turn()["steps"][0]["result"]
    assert len(shown) == copilot_tools.RESULT_LENGTH + 1
    assert shown.startswith("needs a handler:\n  payouts held for sign off: none")
