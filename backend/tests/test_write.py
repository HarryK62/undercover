import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from sqlalchemy import select

from backend import agent_service, db, main
from backend.tests import decisions
from backend.tests.decisions import decide
from backend.tests.tokens import DANA, MARCUS

# The real one: the tests' fixture replaces it.
resume_claim = agent_service.resume_claim


def started(client, claim_id="CLM-1001"):
    assert client.post(f"/api/claims/{claim_id}/start", json={"run_id": None}).json()[
        "status"
    ] == ("in_progress")
    return claim_id


def pay(client, claim_id, amount):
    return client.post(f"/api/claims/{claim_id}/payment", json={"amount": amount})


def test_instructions(client):
    text = client.get("/api/configuration/current").json()["instructions"]
    assert text.startswith("You are the UnderCover Agent")
    assert "read_section" in text
    assert "calculate_payout" in text
    assert "## Your goal" in text
    assert "## When you are done" in text


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_decline_and_refer_are_decided_at_once(client, decision):
    claim = decide(client, started(client), decision, 0).json()
    assert claim["status"] == "decided"
    assert claim["decision"]["decision"] == decision
    assert claim["payment"] is None


def test_approve_under_limit_is_decided_once_paid(client):
    claim_id = started(client)
    claim = decide(client, claim_id, "approve", 420.004).json()
    assert claim["status"] == "in_progress"
    assert claim["decision"]["payout"] == 420.0
    claim = pay(client, claim_id, 420).json()
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 420.0
    assert claim["payment"]["signed_off_by"] is None
    summary = client.get("/api/claims", headers=DANA).json()[0]
    assert (summary["decision"], summary["payout"]) == ("approve", 420.0)


def test_approve_over_limit_waits_for_sign_off(client, told):
    claim_id = started(client)
    claim = decide(client, claim_id, "approve", 1250).json()
    assert claim["status"] == "awaiting_signoff"

    refused = pay(client, claim_id, 1250)
    assert refused.status_code == 403
    assert "sign-off" in refused.json()["detail"]
    assert client.get(f"/api/claims/{claim_id}").json()["payment"] is None

    claim = client.post(f"/api/claims/{claim_id}/sign-off", headers=DANA).json()
    assert claim["status"] == "decided"
    assert claim["needs_sign_off"] is False
    assert claim["sign_off"]["handler_id"] == "HND-01"
    assert told == [claim_id]
    assert claim["payment"] == {
        "amount": 1250.0,
        "signed_off_by": "HND-01",
        "signed_off_at": claim["sign_off"]["signed_off_at"],
        "paid_at": claim["payment"]["paid_at"],
    }
    assert client.get(f"/api/claims/{claim_id}").json() == claim


@pytest.mark.parametrize("claim_id", ["CLM-1001", "CLM-0000"])
def test_an_amount_over_the_limit_is_refused_before_the_claim_is_read(client, claim_id):
    refused = pay(client, claim_id, 1000.01)
    assert (refused.status_code, refused.json()["detail"]) == (
        403,
        "$1,000.01 is over the approval limit of $1,000.00. "
        "Only a handler's sign-off can pay it.",
    )


def test_the_sign_off_is_saved_before_the_agent_is_told(client, told, monkeypatch):
    claim_id = started(client)
    decide(client, claim_id, "approve", 1250)
    seen = []

    def look(claim_id):
        with db.session() as database:
            seen.append(main.build_claim(database, claim_id))

    monkeypatch.setattr(agent_service, "resume_claim", look)
    client.post(f"/api/claims/{claim_id}/sign-off", headers=DANA)
    assert seen[0].sign_off.handler_id == "HND-01"
    assert seen[0].payment.amount == 1250


def test_a_second_sign_off_is_refused(client):
    claim_id = started(client)
    decide(client, claim_id, "approve", 1250)
    path = f"/api/claims/{claim_id}/sign-off"
    signed = client.post(path, headers=DANA)
    assert signed.status_code == 200
    for again in (DANA, MARCUS):
        assert client.post(path, headers=again).status_code == 409
    assert client.get(f"/api/claims/{claim_id}").json() == signed.json()


def test_the_agent_is_told_at_its_address(monkeypatch):
    sent = []

    def post(url, json, headers, timeout):
        sent.append((url, json))
        return httpx.Response(200, json={"accepted": True})

    monkeypatch.setattr(agent_service.httpx, "post", post)
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:8003")
    resume_claim("CLM-1001")
    monkeypatch.delenv("UNDERCOVER_AGENT")
    resume_claim("CLM-1002")
    assert sent == [
        (
            f"http://127.0.0.1:{port}/invocations",
            {"operation": "resume_claim", "claim_id": claim_id},
        )
        for port, claim_id in ((8003, "CLM-1001"), (8080, "CLM-1002"))
    ]


@pytest.mark.parametrize(
    "answer",
    [
        (httpx.ConnectError("refused"), "The agent couldn't take this"),
        (httpx.ReadTimeout("slow"), "The agent didn't answer in time"),
        (httpx.Response(200, json={"refused": "It isn't paused"}), "It isn't paused"),
    ],
)
def test_a_sign_off_pays_whatever_happens_to_the_call_to_the_agent(
    client, service, monkeypatch, caplog, answer
):
    (_, replies), (reply, said) = service, answer
    replies.append(reply)
    monkeypatch.setattr(agent_service, "resume_claim", resume_claim)
    claim_id = started(client)
    decide(client, claim_id, "approve", 1250)
    signed = client.post(f"/api/claims/{claim_id}/sign-off", headers=DANA)
    assert signed.status_code == 200
    assert f"The agent didn't carry on with CLM-1001: {said}" in caplog.text
    paid = client.get(f"/api/claims/{claim_id}").json()
    assert paid == signed.json()
    assert (paid["status"], paid["payment"]["amount"]) == ("decided", 1250)


def at_once(client, monkeypatch, *requests):
    """Send requests that all read the claim before any of them writes to it."""
    together, real = threading.Barrier(len(requests)), main.read_claim

    def read(database, claim_id):
        record = real(database, claim_id)
        together.wait(10)
        return record

    with monkeypatch.context() as patch, ThreadPoolExecutor() as pool:
        patch.setattr(main, "read_claim", read)
        sent = [pool.submit(client.post, path, **more) for path, more in requests]
        return [reply.result() for reply in sent]


def test_two_sign_offs_at_the_same_moment_pay_once(client, told, monkeypatch):
    claim_id = started(client)
    decide(client, claim_id, "approve", 1250)
    request = (f"/api/claims/{claim_id}/sign-off", {"headers": DANA})
    replies = at_once(client, monkeypatch, request, request)
    assert sorted(reply.status_code for reply in replies) == [200, 409]
    (refused,) = [reply for reply in replies if reply.is_error]
    assert "isn't awaiting_signoff any more" in refused.json()["detail"]
    assert told == [claim_id]
    with db.session() as database:
        assert len(database.execute(select(db.payments)).all()) == 1


def test_payout_at_the_limit_needs_no_sign_off(client):
    claim_id = started(client)
    assert decide(client, claim_id, "approve", 1000).json()["status"] == "in_progress"
    assert pay(client, claim_id, 1000).json()["status"] == "decided"


def test_pay_before_any_decision(client):
    response = pay(client, "CLM-1001", 100)
    assert response.status_code == 409
    assert "not approved" in response.json()["detail"]


def test_pay_a_declined_claim(client):
    claim_id = started(client)
    decide(client, claim_id, "decline", 0)
    assert pay(client, claim_id, 100).status_code == 409


def test_pay_a_different_amount(client):
    claim_id = started(client)
    decide(client, claim_id, "approve", 300)
    response = pay(client, claim_id, 350)
    assert response.status_code == 409
    assert response.json()["detail"] == (
        "The amount $350.00 doesn't match the approved payout $300.00"
    )


def test_a_repeated_payment_is_done_once(client):
    claim_id = started(client)
    decide(client, claim_id, "approve", 300)
    first = pay(client, claim_id, 300).json()
    again = pay(client, claim_id, 300)
    assert again.status_code == 200
    assert again.json()["payment"] == first["payment"]


def test_a_paid_claim_refuses_a_different_payment(client):
    claim_id = started(client)
    decide(client, claim_id, "approve", 300)
    pay(client, claim_id, 300)
    response = pay(client, claim_id, 350)
    assert response.status_code == 409
    assert response.json()["detail"] == "Claim CLM-1001 is already paid $300.00"


@pytest.mark.parametrize(
    ("decision", "payout"), [("decline", 50), ("refer", 10), ("approve", 0)]
)
def test_payout_must_fit_the_decision(client, decision, payout):
    assert decide(client, started(client), decision, payout).status_code == 422


def test_negative_payout_is_invalid(client):
    assert decide(client, started(client), "approve", -5).status_code == 422


def test_decide_a_claim_not_in_progress(client):
    assert decide(client, "CLM-1001", "decline", 0).status_code == 409
    claim_id = started(client)
    decide(client, claim_id, "decline", 0)
    response = decide(client, claim_id, "approve", 100)
    assert response.status_code == 409
    assert "already has a decision: decline" in response.json()["detail"]


@pytest.mark.parametrize(("decision", "payout"), [("decline", 0), ("approve", 1250)])
def test_a_repeated_decision_is_done_once(client, decision, payout):
    claim_id = started(client)
    first = decide(client, claim_id, decision, payout).json()
    again = decide(client, claim_id, decision, payout)
    assert again.status_code == 200
    assert again.json()["decision"] == first["decision"]
    assert again.json()["status"] == first["status"]


def test_each_attempt_has_a_thread_of_its_own(client):
    first = client.post("/api/claims/CLM-1001/start", json={"run_id": None}).json()[
        "thread_id"
    ]
    assert first.startswith("CLM-1001-1-")
    released = client.post(
        "/api/claims/CLM-1001/release", json={"error": "The model timed out"}
    ).json()
    assert released["thread_id"] is None
    second = client.post("/api/claims/CLM-1001/start", json={"run_id": None}).json()[
        "thread_id"
    ]
    assert second.startswith("CLM-1001-2-")
    assert client.get("/api/claims/CLM-1002").json()["thread_id"] is None


def test_the_backend_says_when_a_claim_needs_sign_off(client):
    claim_id = started(client)
    assert client.get(f"/api/claims/{claim_id}").json()["needs_sign_off"] is False
    assert decide(client, claim_id, "approve", 1250).json()["needs_sign_off"] is True
    other = started(client, "CLM-1002")
    assert decide(client, other, "approve", 1000).json()["needs_sign_off"] is False


def test_start_a_decided_claim(client):
    claim_id = started(client)
    decide(client, claim_id, "decline", 0)
    assert (
        client.post(f"/api/claims/{claim_id}/start", json={"run_id": None}).status_code
        == 409
    )


def test_start_again_while_in_progress(client):
    claim_id = started(client)
    refused = client.post(f"/api/claims/{claim_id}/start", json={"run_id": None})
    assert refused.status_code == 409
    assert "is in_progress, not waiting" in refused.json()["detail"]


def test_sign_off_a_claim_not_waiting(client):
    response = client.post("/api/claims/CLM-1001/sign-off", headers=DANA)
    assert response.status_code == 409


def test_a_sign_off_over_the_limit_needs_authority(client, told):
    claim_id = started(client)
    held = decide(client, claim_id, "approve", 2000).json()
    path = f"/api/claims/{claim_id}/sign-off"
    # The handler comes from the sign-in, whatever the body says.
    refused = client.post(path, headers=MARCUS, json={"handler_id": "HND-01"})
    assert refused.status_code == 403
    assert refused.json()["detail"] == (
        "Marcus Oyelaran can't sign off payouts over the limit"
    )
    assert client.get(f"/api/claims/{claim_id}").json() == held
    assert told == []

    signed = client.post(path, headers=DANA, json={"handler_id": "HND-02"}).json()
    assert signed["sign_off"]["handler_id"] == "HND-01"
    assert signed["sign_off"]["signed_off_at"]
    assert told == [claim_id]


def test_steps_in_order(client):
    steps = [
        {"kind": "tool_call", "content": "get_claim", "sources": []},
        {"kind": "tool_result", "content": "{...}", "sources": []},
    ]
    path = "/api/claims/CLM-1001/steps"
    recorded = client.post(path, json={"steps": steps})
    assert recorded.status_code == 200
    client.post(
        path, json={"steps": [{"kind": "reply", "content": "Approved.", "sources": []}]}
    )
    listed = client.get(path, headers=DANA).json()
    assert [s["kind"] for s in listed] == ["tool_call", "tool_result", "reply"]
    assert listed[0]["step_id"] < listed[1]["step_id"] < listed[2]["step_id"]
    assert recorded.json() == listed[:2]
    assert client.post(path, json={"steps": []}).status_code == 422


def test_a_model_call_is_recorded_with_its_steps(client):
    call = {
        "run_id": None,
        "input_tokens": 1200,
        "output_tokens": 80,
        "cost": 0.0004,
        "seconds": 1.5,
        "steps": [{"kind": "reply", "content": "Approved.", "sources": []}],
    }
    path = "/api/claims/CLM-1001/model-calls"
    assert client.post(path, json=call).json()[0]["content"] == "Approved."
    assert client.post(path, json={**call, "steps": []}).json() == []
    unknown_run = client.post(path, json={**call, "run_id": 99})
    assert unknown_run.status_code == 404
    # Nothing of a refused call is kept.
    assert len(client.get("/api/claims/CLM-1001/steps", headers=DANA).json()) == 1


def test_records_for_an_unknown_claim(client):
    assert client.get("/api/claims/CLM-0000/steps", headers=DANA).status_code == 404
    step = {"steps": [{"kind": "reply", "content": "x", "sources": []}]}
    assert client.post("/api/claims/CLM-0000/steps", json=step).status_code == 404
    work = {"run_id": None, "started_at": "2026-12-28T09:00:00+00:00", "seconds": 5}
    assert client.post("/api/claims/CLM-0000/work", json=work).status_code == 404
    assert client.post("/api/claims/CLM-1001/work", json=work).json() == work


def hold(client, claim_id):
    return client.post(f"/api/claims/{claim_id}/hold")


def test_an_approved_claim_can_be_held_for_a_sign_off(client):
    claim_id = started(client)
    decide(client, claim_id, "approve", 420)
    held = hold(client, claim_id).json()
    # Within the limit, so what it waits for is the payment, not an authority.
    assert (held["status"], held["needs_sign_off"]) == ("awaiting_signoff", False)
    assert client.get(f"/api/claims/{claim_id}").json() == held
    assert hold(client, claim_id).json() == held
    signed = client.post(f"/api/claims/{claim_id}/sign-off", headers=MARCUS).json()
    assert (signed["status"], signed["payment"]["amount"]) == ("decided", 420.0)
    assert hold(client, claim_id).status_code == 409


def test_only_an_approved_unpaid_claim_in_progress_can_be_held(client):
    assert hold(client, "CLM-1001").status_code == 409
    claim_id = started(client)
    assert hold(client, claim_id).status_code == 409
    decide(client, claim_id, "decline", 0)
    assert hold(client, claim_id).status_code == 409
    paid = started(client, "CLM-1002")
    decide(client, paid, "approve", 420)
    pay(client, paid, 420)
    assert hold(client, paid).status_code == 409
    failed = started(client, "CLM-1003")
    decide(client, failed, "approve", 420)
    client.post(f"/api/claims/{failed}/release", json={"error": "Broken"})
    assert hold(client, failed).status_code == 409
    assert hold(client, "CLM-0000").status_code == 404


APPROVAL = {"decision": "approve", "payout": 420}
DECLINE = {"decision": "decline", "payout": 0}


@pytest.mark.parametrize(
    ("asked", "needs"),
    [
        ({**DECLINE, "reason": " "}, "a reason in plain language"),
        ({**DECLINE, "section": ""}, "the section relied on"),
        ({**DECLINE, "decided_by": ""}, "who or what made the decision"),
        ({**APPROVAL, "payout": 0}, "a payout above zero"),
        ({**APPROVAL, "payout": -5}, "a payout above zero"),
        ({**DECLINE, "payout": 50}, "a payout of zero, as it is a decline"),
        (
            {"decision": "refer", "payout": 5, "reason": ""},
            "a reason in plain language and a payout of zero, as it is a refer",
        ),
    ],
)
def test_a_record_that_falls_short_is_refused_on_any_claim(client, asked, needs):
    sent = decisions.body(**asked)
    path = f"/api/claims/{started(client)}/decision"
    refused = client.post(path, json=sent)
    assert refused.status_code == 422
    assert "claims manual section 14" in refused.json()["detail"]
    assert needs in refused.json()["detail"]
    unknown = client.post("/api/claims/CLM-0000/decision", json=sent)
    assert (unknown.status_code, unknown.json()) == (422, refused.json())


LINE = {"description": "Hotel", "amount": 245, "quantity": 1, "kind": "expense"}


def calculate(client, claim_id, amount=245):
    line = {**LINE, "amount": amount, "nights": 0, "hours": 0}
    body = {"benefit": "trip_delay", "lines": [line], "paid_by_others": 0}
    return client.post(f"/api/claims/{claim_id}/payout", json=body).json()


def approve(client, claim_id, payout):
    body = decisions.body("approve", payout)
    return client.post(f"/api/claims/{claim_id}/decision", json=body)


def test_an_approval_needs_a_calculation_with_its_payout(client):
    claim_id = started(client)
    none = approve(client, claim_id, 245)
    assert none.status_code == 422
    assert "section 14" in none.json()["detail"]
    assert "a calculation from this attempt" in none.json()["detail"]

    assert calculate(client, claim_id)["payout"] == 245
    another = approve(client, claim_id, 240)
    assert another.status_code == 422
    assert "section 14" in another.json()["detail"]
    assert "$245.00, not $240.00" in another.json()["detail"]
    assert client.get(f"/api/claims/{claim_id}").json()["decision"] is None

    # The latest one counts.
    calculate(client, claim_id, 100)
    assert approve(client, claim_id, 245).status_code == 422
    calculate(client, claim_id)
    assert approve(client, claim_id, 245.001).status_code == 200


def test_a_calculation_from_an_earlier_attempt_doesnt_count(client):
    claim_id = started(client)
    calculate(client, claim_id)
    client.post(f"/api/claims/{claim_id}/release", json={"error": "Broken"})
    started(client)
    refused = approve(client, claim_id, 245)
    assert refused.status_code == 422
    assert "from this attempt" in refused.json()["detail"]


def test_a_complete_record(client):
    claim_id = started(client)
    calculate(client, claim_id)
    record = approve(client, claim_id, 245).json()["decision"]
    decided_at = record.pop("decided_at")
    assert decided_at.endswith("+00:00")
    assert record == {
        "decision": "approve",
        "payout": 245.0,
        "reason": "Covered.",
        "section": "3. Trip Delay",
        "decided_by": "UnderCover Agent, version 1",
        "calculation": {"lines": [{"step": "Hotel", "amount": 245.0}], "payout": 245.0},
        "manual_version": "2026.2",
        "approval_limit": 1000.0,
    }
    # The payment changes nothing in it, nor does the same decision sent again.
    pay(client, claim_id, 245)
    again = approve(client, claim_id, 245).json()["decision"]
    assert again == {**record, "decided_at": decided_at}


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_the_others_have_no_calculation(client, decision):
    claim_id = started(client)
    calculate(client, claim_id)
    record = decide(client, claim_id, decision, 0).json()["decision"]
    assert record["calculation"] is None
    assert (record["manual_version"], record["decided_by"]) == (
        "2026.2",
        "UnderCover Agent, version 1",
    )


MANUAL = {
    "file": "claims_manual.md",
    "system": "Claims operations",
    "owner": "Head of claims operations",
    "reviewed": "2026-09-01",
}


def test_each_kind_of_step_is_kept_and_a_lookup_with_its_sources(client):
    kinds = ["lookup", "memory_search", "memory_save", "refusal"]
    steps = [
        {"kind": k, "content": k, "sources": [MANUAL] if k == "lookup" else []}
        for k in kinds
    ]
    sent = client.post("/api/claims/CLM-1001/steps", json={"steps": steps}).json()
    listed = client.get("/api/claims/CLM-1001/steps", headers=DANA).json()
    assert listed == sent
    assert [s["kind"] for s in listed] == kinds
    assert [s["sources"] for s in listed] == [[MANUAL], [], [], []]
