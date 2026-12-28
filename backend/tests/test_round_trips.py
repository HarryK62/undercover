"""On Supabase each statement, `BEGIN` and `COMMIT` is a round trip of about 250 ms,
so these tests count what the operations on the way to a payment send."""

from dataclasses import dataclass, field

import pytest
from sqlalchemy import event

from backend import db
from backend.tests.tokens import DANA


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
    return client.post(f"/api/claims/{claim_id}/sign-off", headers=DANA)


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


def test_a_model_call_sends_two_statements_without_a_transaction(client, sent):
    call = {"run_id": None, "input_tokens": 9, "output_tokens": 1, "cost": 0.001}
    call["seconds"] = 2
    steps = [{"kind": "reply", "content": "Hello."}]
    path = "/api/claims/CLM-1001/model-calls"
    assert client.post(path, json={**call, "steps": steps}).status_code == 200
    assert (sent.statements, sent.commits) == (["INSERT", "INSERT"], 0)
    assert sent.autocommit == [True, True]


def test_a_start_sends_two_statements_in_one_transaction(client, sent):
    reply = client.post("/api/claims/CLM-1003/start")
    assert (sent.statements, sent.commits) == (["SELECT", "UPDATE"], 1)
    assert reply.json() == client.get("/api/claims/CLM-1003").json()


@pytest.mark.parametrize(
    ("decision", "payout", "status"),
    [
        ("approve", 420.004, "in_progress"),
        ("approve", 3750, "awaiting_signoff"),
        ("decline", 0, "decided"),
        ("refer", 0, "decided"),
    ],
)
def test_a_decision_reads_the_claim_once(client, sent, decision, payout, status):
    start(client)
    sent.statements.clear()
    sent.commits = 0
    body = {"decision": decision, "payout": payout, "reason": "The reason."}
    body["policy_section"] = "3. Trip Delay"
    reply = client.post("/api/claims/CLM-1003/decision", json=body)
    # An approval under the limit stays in progress until it is paid.
    changed = [] if status == "in_progress" else ["UPDATE"]
    assert (sent.statements, sent.commits) == (["SELECT", "INSERT", *changed], 1)
    assert reply.json()["status"] == status
    assert reply.json() == client.get("/api/claims/CLM-1003").json()


def test_every_read_runs_without_a_transaction(client, sent):
    for path in (
        "/api/claims",
        "/api/claims/CLM-1003/steps",
        "/api/policies/POL-2003",
        "/api/handlers",
        "/api/dispatches/latest",
        "/api/documents",
    ):
        assert client.get(path, headers=DANA).status_code == 200
    assert sent.autocommit
    assert all(sent.autocommit)
    assert sent.commits == 0


def test_a_sign_off_pays_with_four_statements_in_one_transaction(client, sent):
    approve(client, 3750)
    sent.statements.clear()
    sent.commits = 0
    reply = sign_off(client)
    assert reply.status_code == 200
    assert sent.statements == ["SELECT", "INSERT", "INSERT", "UPDATE"]
    assert sent.commits == 1
    claim = reply.json()
    assert claim["status"] == "decided"
    assert claim["payment"]["signed_off_by"] == "HND-01"
    assert claim["needs_sign_off"] is False
    assert claim["sign_off"]["handler_id"] == "HND-01"
    assert claim == client.get("/api/claims/CLM-1003").json()


def test_a_payment_sends_four_statements_in_one_transaction(client, sent):
    approve(client, 420)
    sent.statements.clear()
    sent.commits = 0
    reply = client.post("/api/claims/CLM-1003/payment", json={"amount": 420})
    assert reply.status_code == 200
    # The limit is read first, on its own.
    assert sent.statements == ["SELECT", "SELECT", "INSERT", "UPDATE"]
    assert sent.commits == 1
    claim = reply.json()
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 420
    assert claim == client.get("/api/claims/CLM-1003").json()


def test_a_repeat_payment_sends_two_statements(client, sent):
    approve(client, 420, "CLM-1001")
    client.post("/api/claims/CLM-1001/payment", json={"amount": 420})
    sent.statements.clear()
    reply = client.post("/api/claims/CLM-1001/payment", json={"amount": 420})
    assert reply.status_code == 200
    assert sent.statements == ["SELECT", "SELECT"]


def test_what_never_changes_is_read_from_memory(client, sent):
    for path in (
        "/api/policies/POL-2003",
        "/api/customers/CUS-3001/history",
        "/api/handlers",
        "/api/documents",
        "/api/documents/manual/sections/7",
        "/api/documents/search?query=animal",
    ):
        assert client.get(path, headers=DANA).status_code == 200
    assert sent.statements == []
    assert sent.commits == 0


def test_a_payout_is_worked_out_from_one_statement(client, sent):
    body = {"benefit": "trip_delay", "lines": [], "paid_by_others": 0}
    assert client.post("/api/claims/CLM-1001/payout", json=body).status_code == 200
    assert (sent.statements, sent.autocommit) == (["SELECT"], [True])
    assert sent.commits == 0
