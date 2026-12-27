import pytest

from backend import db, main

# The real one: the tests' fixture replaces main.notify_agent.
notify_agent = main.notify_agent


def decide(client, claim_id, decision, payout):
    return client.post(
        f"/api/claims/{claim_id}/decision",
        json={
            "decision": decision,
            "payout": payout,
            "reason": "Covered by the policy.",
            "policy_section": "3. Trip Delay",
        },
    )


def started(client, claim_id="CLM-1001"):
    assert client.post(f"/api/claims/{claim_id}/start").json()["status"] == (
        "in_progress"
    )
    return claim_id


def pay(client, claim_id, amount):
    return client.post(f"/api/claims/{claim_id}/payment", json={"amount": amount})


def test_instructions(client):
    text = client.get("/api/instructions/claim").json()["text"]
    assert text.startswith("You are the UnderCover Agent")
    assert "read_section" in text
    assert "calculate_payout" in text
    queue = client.get("/api/instructions/queue").json()["text"]
    assert "write_todos" in queue
    assert "work_claim" in queue
    assert "Don't use lists, bullets" in queue
    for instructions in (text, queue):
        assert "## Your goal" in instructions
        assert "## When you are done" in instructions
    assert client.get("/api/instructions/evals").status_code == 404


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
    summary = client.get("/api/claims").json()[0]
    assert (summary["decision"], summary["payout"]) == ("approve", 420.0)


def test_approve_over_limit_waits_for_sign_off(client, told):
    claim_id = started(client)
    claim = decide(client, claim_id, "approve", 1250).json()
    assert claim["status"] == "awaiting_signoff"

    refused = pay(client, claim_id, 1250)
    assert refused.status_code == 409
    assert "sign-off" in refused.json()["detail"]
    assert client.get(f"/api/claims/{claim_id}").json()["payment"] is None

    claim = client.post(
        f"/api/claims/{claim_id}/sign-off", json={"handler_id": "HND-02"}
    ).json()
    assert claim["status"] == "in_progress"
    assert claim["payment"] is None
    assert claim["needs_sign_off"] is False
    assert claim["sign_off"]["handler_id"] == "HND-02"
    assert told == [claim_id]

    paid = pay(client, claim_id, 1250).json()
    assert paid["status"] == "decided"
    assert paid["payment"] == {
        "amount": 1250.0,
        "signed_off_by": "HND-02",
        "signed_off_at": claim["sign_off"]["signed_off_at"],
        "paid_at": paid["payment"]["paid_at"],
    }


def test_the_sign_off_is_saved_before_the_agent_is_told(client, told, monkeypatch):
    claim_id = started(client)
    decide(client, claim_id, "approve", 1250)
    seen = []

    def look(claim_id):
        with db.session() as database:
            seen.append(main.sign_off_of(database, claim_id))

    monkeypatch.setattr(main, "notify_agent", look)
    client.post(f"/api/claims/{claim_id}/sign-off", json={"handler_id": "HND-01"})
    assert seen[0] is not None
    assert seen[0].handler_id == "HND-01"


def test_a_second_sign_off_is_refused(client):
    claim_id = started(client)
    decide(client, claim_id, "approve", 1250)
    path = f"/api/claims/{claim_id}/sign-off"
    assert client.post(path, json={"handler_id": "HND-01"}).status_code == 200
    assert client.post(path, json={"handler_id": "HND-02"}).status_code == 409


def test_the_agent_is_told_at_its_address(monkeypatch):
    sent = []
    monkeypatch.setattr(main.httpx, "post", lambda url, timeout: sent.append(url))
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:8003")
    notify_agent("CLM-1001")
    monkeypatch.delenv("UNDERCOVER_AGENT")
    notify_agent("CLM-1002")
    assert sent == [
        "http://127.0.0.1:8003/claims/CLM-1001/resume",
        "http://127.0.0.1:8002/claims/CLM-1002/resume",
    ]


def test_a_sign_off_stands_if_the_agent_cant_be_reached(monkeypatch, caplog):
    def refused(url, timeout):
        raise main.httpx.ConnectError("refused")

    monkeypatch.setattr(main.httpx, "post", refused)
    notify_agent("CLM-1001")
    assert "The agent wasn't told about CLM-1001" in caplog.text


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
    first = client.post("/api/claims/CLM-1001/start").json()["thread_id"]
    assert first.startswith("CLM-1001-1-")
    released = client.post(
        "/api/claims/CLM-1001/release", json={"error": "The model timed out"}
    ).json()
    assert released["thread_id"] is None
    second = client.post("/api/claims/CLM-1001/start").json()["thread_id"]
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
    assert client.post(f"/api/claims/{claim_id}/start").status_code == 409


def test_start_again_while_in_progress(client):
    started(client)
    started(client)


def test_sign_off_by_unknown_handler(client):
    claim_id = started(client)
    decide(client, claim_id, "approve", 2000)
    response = client.post(
        f"/api/claims/{claim_id}/sign-off", json={"handler_id": "HND-99"}
    )
    assert response.status_code == 404


def test_sign_off_a_claim_not_waiting(client):
    response = client.post(
        "/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"}
    )
    assert response.status_code == 409


def test_sign_off_needs_authority(client, monkeypatch):
    claim_id = started(client)
    decide(client, claim_id, "approve", 2000)
    real_load = main.load

    def junior(database, table, key, value):
        record = real_load(database, table, key, value)
        if table == "handlers":
            record["can_approve_over_limit"] = False
        return record

    monkeypatch.setattr(main, "load", junior)
    response = client.post(
        f"/api/claims/{claim_id}/sign-off", json={"handler_id": "HND-03"}
    )
    assert response.status_code == 403


def test_steps_in_order(client):
    steps = [
        {"kind": "tool_call", "content": "get_claim"},
        {"kind": "tool_result", "content": "{...}"},
    ]
    path = "/api/claims/CLM-1001/steps"
    recorded = client.post(path, json={"steps": steps})
    assert recorded.status_code == 200
    client.post(path, json={"steps": [{"kind": "reply", "content": "Approved."}]})
    listed = client.get(path).json()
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
        "steps": [{"kind": "reply", "content": "Approved."}],
    }
    path = "/api/claims/CLM-1001/model-calls"
    assert client.post(path, json=call).json()[0]["content"] == "Approved."
    assert client.post(path, json={**call, "steps": []}).json() == []
    unknown_run = client.post(path, json={**call, "run_id": 99})
    assert unknown_run.status_code == 404
    # Nothing of a refused call is kept.
    assert len(client.get("/api/claims/CLM-1001/steps").json()) == 1


def test_records_for_an_unknown_claim(client):
    assert client.get("/api/claims/CLM-0000/steps").status_code == 404
    step = {"steps": [{"kind": "reply", "content": "x"}]}
    assert client.post("/api/claims/CLM-0000/steps", json=step).status_code == 404
    work = {"run_id": None, "started_at": "2026-12-28T09:00:00+00:00", "seconds": 5}
    assert client.post("/api/claims/CLM-0000/work", json=work).status_code == 404
    assert client.post("/api/claims/CLM-1001/work", json=work).json() == work
