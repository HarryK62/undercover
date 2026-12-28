"""On Supabase each statement, `BEGIN` and `COMMIT` is a round trip of about 250 ms,
so these tests count what the operations on the way to a payment send."""

from dataclasses import dataclass, field

import pytest
from sqlalchemy import event

from backend import db


@dataclass
class Sent:
    """What one request sent to the database."""

    statements: list[str] = field(default_factory=list)
    autocommit: list[bool] = field(default_factory=list)
    commits: int = 0


@pytest.fixture
def sent(client):
    """Record what the next request sends, once the backend has started."""
    record = Sent()

    def statement(connection, cursor, text, *rest):
        record.statements.append(text.split()[0])
        isolation = connection.get_execution_options().get("isolation_level")
        record.autocommit.append(isolation == "AUTOCOMMIT")

    def commit(connection):
        record.commits += 1

    engine = db.engine()
    event.listen(engine, "before_cursor_execute", statement)
    event.listen(engine, "commit", commit)
    yield record
    event.remove(engine, "before_cursor_execute", statement)
    event.remove(engine, "commit", commit)


def start(client, claim_id="CLM-1003"):
    assert client.post(f"/api/claims/{claim_id}/start").status_code == 200


def approve(client, payout, claim_id="CLM-1003"):
    start(client, claim_id)
    reply = client.post(
        f"/api/claims/{claim_id}/decision",
        json={
            "decision": "approve",
            "payout": payout,
            "reason": "Covered.",
            "policy_section": "2. Trip Cancellation and Interruption",
        },
    )
    assert reply.status_code == 200


def sign_off(client, claim_id="CLM-1003"):
    return client.post(
        f"/api/claims/{claim_id}/sign-off", json={"handler_id": "HND-01"}
    )


def test_a_claim_is_read_in_one_statement_without_a_transaction(client, sent):
    approve(client, 3750)
    sent.statements.clear()
    sent.autocommit.clear()
    sent.commits = 0
    claim = client.get("/api/claims/CLM-1003").json()
    assert claim["decision"]["payout"] == 3750
    assert claim["needs_sign_off"] is True
    assert sent.statements == ["SELECT"]
    assert sent.autocommit == [True]
    assert sent.commits == 0


def test_every_read_runs_without_a_transaction(client, sent):
    for path in (
        "/api/claims",
        "/api/claims/CLM-1003/steps",
        "/api/policies/POL-2003",
        "/api/handlers",
        "/api/dispatches/latest",
        "/api/documents",
    ):
        assert client.get(path).status_code == 200
    assert sent.autocommit
    assert all(sent.autocommit)
    assert sent.commits == 0


def test_a_sign_off_sends_three_statements_in_one_transaction(client, sent):
    approve(client, 3750)
    sent.statements.clear()
    sent.commits = 0
    reply = sign_off(client)
    assert reply.status_code == 200
    assert sent.statements == ["SELECT", "INSERT", "UPDATE"]
    assert sent.commits == 1
    claim = reply.json()
    assert claim["status"] == "in_progress"
    assert claim["needs_sign_off"] is False
    assert claim["sign_off"]["handler_id"] == "HND-01"
    assert claim == client.get("/api/claims/CLM-1003").json()


def test_a_payment_sends_three_statements_in_one_transaction(client, sent):
    approve(client, 3750)
    sign_off(client)
    sent.statements.clear()
    sent.commits = 0
    reply = client.post("/api/claims/CLM-1003/payment", json={"amount": 3750})
    assert reply.status_code == 200
    assert sent.statements == ["SELECT", "INSERT", "UPDATE"]
    assert sent.commits == 1
    claim = reply.json()
    assert claim["status"] == "decided"
    assert claim["payment"]["signed_off_by"] == "HND-01"
    assert claim == client.get("/api/claims/CLM-1003").json()


def test_a_repeat_payment_sends_one_statement(client, sent):
    approve(client, 420, "CLM-1001")
    client.post("/api/claims/CLM-1001/payment", json={"amount": 420})
    sent.statements.clear()
    reply = client.post("/api/claims/CLM-1001/payment", json={"amount": 420})
    assert reply.status_code == 200
    assert sent.statements == ["SELECT"]


def test_what_never_changes_is_read_from_memory(client, sent):
    for path in (
        "/api/policies/POL-2003",
        "/api/customers/CUS-3001/history",
        "/api/handlers",
        "/api/documents",
        "/api/documents/manual/sections/7",
        "/api/documents/search?query=animal",
    ):
        assert client.get(path).status_code == 200
    assert sent.statements == []
    assert sent.commits == 0


def test_a_payout_is_worked_out_from_one_statement(client, sent):
    body = {"benefit": "trip_delay", "lines": [], "paid_by_others": 0}
    assert client.post("/api/claims/CLM-1001/payout", json=body).status_code == 200
    assert (sent.statements, sent.autocommit) == (["SELECT"], [True])
    assert sent.commits == 0
