"""Sending an approval back to the agent, and which of its callers gets the claim."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from backend import db
from backend.tests.decisions import body, decide
from backend.tests.test_runs import dispatch, finish, latest, release, start
from backend.tests.test_write import at_once
from backend.tests.tokens import DANA, MARCUS, PRIYA

NOTE = "The taxis aren't covered."
CLAIM = "/api/claims/CLM-1001"


def held(client, payout=1250):
    start(client)
    assert decide(client, "CLM-1001", "approve", payout).status_code == 200


def send_back(client, note=NOTE, headers=DANA, claim_id="CLM-1001"):
    path = f"/api/claims/{claim_id}/send-back"
    return client.post(path, json={"note": note}, headers=headers)


def take(client, *, resuming):
    return client.post(f"{CLAIM}/take", json={"run_id": None, "resuming": resuming})


def to_work(client):
    run_id = dispatch(client).json()["run_id"]
    claims = client.get(f"/api/runs/{run_id}/claims").json()
    finish(client, run_id)
    return claims


def quiet_for(minutes):
    then = datetime.now(UTC) - timedelta(minutes=minutes)
    heard_at = then.isoformat(timespec="milliseconds")
    with db.session() as database:
        database.execute(update(db.claims).values(heard_at=heard_at))


def test_a_decision_is_kept_with_its_note_and_cleared(client, told):
    held(client)
    before = client.get(CLAIM).json()["decision"]
    claim = send_back(client, f"  {NOTE} ").json()
    assert (claim["status"], claim["decision"]) == ("sent_back", None)
    assert (claim["payment"], claim["sign_off"]) == (None, None)
    (sent,) = claim["sent_back"]
    assert sent["decision"] == before
    assert (sent["note"], sent["sent_by"]) == (NOTE, "Dana Whitfield")
    assert sent["sent_at"]
    assert client.get(CLAIM).json() == claim
    assert told == ["CLM-1001"]
    steps = client.get(f"{CLAIM}/steps", headers=DANA).json()
    assert [(s["kind"], s["content"]) for s in steps] == [
        ("sent_back", f"Dana Whitfield: {NOTE}")
    ]
    with db.session() as database:
        assert (
            database.execute(select(db.claims.c.calculation)).scalars().all()
            == [None] * 26
        )


def test_a_claim_can_be_sent_back_twice(client):
    held(client)
    send_back(client)
    take(client, resuming=True)
    decide(client, "CLM-1001", "approve", 1100)
    claim = send_back(client, "Still too much.").json()
    assert [
        (s["decision"]["payout"], s["note"], s["sent_by"]) for s in claim["sent_back"]
    ] == [
        (1250, NOTE, "Dana Whitfield"),
        (1100, "Still too much.", "Dana Whitfield"),
    ]
    assert client.get(CLAIM).json() == claim


def test_only_a_claim_waiting_for_sign_off_is_sent_back(client, told):
    assert send_back(client).status_code == 409
    start(client)
    assert send_back(client).status_code == 409
    decide(client, "CLM-1001", "approve", 300)
    assert send_back(client).status_code == 409
    for _ in range(2):
        release(client)
        start(client)
    # Left for a handler, who can sign it off but not send it back.
    assert client.get(CLAIM).json()["status"] == "needs_handler"
    refused = send_back(client)
    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        "Claim CLM-1001 is needs_handler, not waiting for sign-off",
    )
    assert send_back(client, claim_id="CLM-9999").status_code == 404
    assert told == []


def test_a_copy_isnt_sent_back(client):
    run = dispatch(client, kind="evaluation", claim_set="evaluation", tiny=True).json()
    copy = client.get(f"/api/runs/{run['run_id']}/claims").json()[0]
    start(client, copy)
    decide(client, copy, "approve", 1250)
    refused = send_back(client, claim_id=copy)
    assert refused.status_code == 409
    assert "nobody can send it back" in refused.json()["detail"]


def test_who_may_send_a_claim_back(client):
    held(client)
    refused = send_back(client, headers=MARCUS)
    assert refused.status_code == 403
    assert refused.json()["detail"] == (
        "Marcus Oyelaran can't send back payouts over the limit"
    )
    assert client.get(CLAIM).json()["status"] == "awaiting_signoff"


def test_any_handler_sends_back_a_payment_the_gateway_refused(client):
    held(client, 300)
    client.post(f"{CLAIM}/hold")
    assert send_back(client, headers=PRIYA).json()["status"] == "sent_back"


@pytest.mark.parametrize("note", ["", "   ", "x" * 1001])
def test_a_note_is_checked(client, note):
    held(client)
    assert send_back(client, note).status_code == 422
    assert send_back(client, "x" * 1000).status_code == 200


def test_a_sign_off_and_a_send_back_at_the_same_moment(client, told, monkeypatch):
    held(client)
    replies = at_once(
        client,
        monkeypatch,
        (f"{CLAIM}/sign-off", {"headers": DANA}),
        (f"{CLAIM}/send-back", {"headers": DANA, "json": {"note": NOTE}}),
    )
    assert sorted(reply.status_code for reply in replies) == [200, 409]
    claim = client.get(CLAIM).json()
    signed = replies[0].status_code == 200
    assert claim["status"] == ("decided" if signed else "sent_back")
    assert (claim["payment"] is not None) == signed
    assert (claim["sent_back"] == []) == signed
    assert told == ["CLM-1001"]


def test_an_approval_needs_a_new_calculation(client):
    held(client)
    send_back(client)
    take(client, resuming=True)
    again = client.post(f"{CLAIM}/decision", json=body("approve", 1250))
    assert again.status_code == 422
    assert decide(client, "CLM-1001", "approve", 300).json()["status"] == "in_progress"


def test_one_caller_gets_a_claim_sent_back(client, monkeypatch):
    held(client)
    send_back(client)
    replies = at_once(
        client,
        monkeypatch,
        (f"{CLAIM}/take", {"json": {"run_id": None, "resuming": True}}),
        (f"{CLAIM}/take", {"json": {"run_id": None, "resuming": False}}),
    )
    assert sorted(reply.status_code for reply in replies) == [200, 409]
    assert client.get(CLAIM).json()["status"] == "in_progress"
    assert take(client, resuming=True).status_code == 409


def test_a_dispatch_leaves_a_claim_a_resume_is_working(client):
    held(client)
    send_back(client)
    assert "CLM-1001" in to_work(client)
    take(client, resuming=True)
    assert "CLM-1001" not in to_work(client)
    refused = take(client, resuming=False)
    assert "being worked after a handler's answer" in refused.json()["detail"]
    quiet_for(4)
    assert take(client, resuming=False).status_code == 409
    quiet_for(6)
    assert "CLM-1001" in to_work(client)
    # The resume was only slow, so its next word keeps the claim.
    assert client.post(f"{CLAIM}/heard").status_code == 200
    assert "CLM-1001" not in to_work(client)
    quiet_for(6)
    assert take(client, resuming=False).status_code == 200


def test_only_a_claim_to_be_worked_is_taken(client):
    assert take(client, resuming=False).status_code == 409
    start(client)
    # One a stopped dispatch left is for the next dispatch, not a resume.
    assert take(client, resuming=True).status_code == 409
    assert take(client, resuming=False).status_code == 200
    held_by_nobody = client.post("/api/claims/CLM-1002/heard")
    assert held_by_nobody.status_code == 200
    assert client.get("/api/claims/CLM-1002").json()["status"] == "waiting"


def test_two_starts_at_the_same_moment_start_one_attempt(client, monkeypatch):
    request = (f"{CLAIM}/start", {"json": {"run_id": None}})
    replies = at_once(client, monkeypatch, request, request)
    assert sorted(reply.status_code for reply in replies) == [200, 409]
    assert client.get(CLAIM).json()["attempts"] == 1


def test_the_summary_names_the_claims_sent_back(client):
    run_id = dispatch(client).json()["run_id"]
    held(client)
    send_back(client)
    finish(client, run_id)
    assert latest(client)["summary"]["sent_back"] == ["CLM-1001"]
