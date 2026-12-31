"""What the Copilot looks up that the dashboard didn't need: customers by name, and the
payouts over the limit."""

import json

import pytest

from backend import db
from backend.tests.decisions import decide
from backend.tests.evaluations import evaluate
from backend.tests.tokens import DANA, MARCUS

COUNT = "/api/payouts-over-limit"


def find(client, name):
    reply = client.get("/api/customers", params={"name": name}, headers=DANA)
    return [customer["name"] for customer in reply.json()]


def approve(client, claim_id, payout):
    client.post(f"/api/claims/{claim_id}/start", json={"run_id": None})
    assert decide(client, claim_id, "approve", payout).status_code == 200


def sign_off(client, claim_id):
    assert (
        client.post(f"/api/claims/{claim_id}/sign-off", headers=DANA).status_code == 200
    )


def count(client):
    found = client.get(COUNT, headers=DANA).json()
    return found["paid"], found["signed_off"]


@pytest.mark.parametrize("name", ["Maya Patel", "maya", "PATEL", " ya pa "])
def test_a_customer_is_found_by_part_of_their_name(client, name):
    assert find(client, name) == ["Maya Patel"]


def test_a_name_nobody_has_finds_nobody(client):
    assert find(client, "Nobody at all") == []
    blank = client.get("/api/customers", params={"name": " "}, headers=DANA)
    assert blank.status_code == 422


def test_a_customer_comes_with_policies_and_claims(client):
    approve(client, "CLM-1001", 420)
    (maya,) = client.get("/api/customers", params={"name": "maya"}, headers=DANA).json()
    assert maya["customer_id"] == "CUS-3001"
    assert [policy["policy_id"] for policy in maya["policies"]] == ["POL-2001"]
    assert maya["previous_claims"][0]["claim_id"] == "CLM-0412"
    (claim,) = maya["claims"]
    assert (claim["claim_id"], claim["status"]) == ("CLM-1001", "in_progress")
    assert (claim["decision"], claim["payout"]) == ("approve", 420)
    assert client.get("/api/customers/CUS-3001", headers=DANA).json() == maya


def test_no_customer_comes_with_contact_details(client):
    for record in json.loads(db.read("customers.json")):
        found = client.get(f"/api/customers/{record['customer_id']}", headers=DANA)
        assert set(found.json()) == {
            "customer_id",
            "customer_since",
            "name",
            "previous_claims",
            "policies",
            "claims",
        }
        for private in ("email", "phone", "address", "date_of_birth"):
            assert str(record[private]) not in found.text


def test_an_unknown_customer_is_not_found(client):
    assert client.get("/api/customers/CUS-0000", headers=DANA).status_code == 404


def test_an_evaluations_copies_arent_a_customers_claims(client):
    evaluate(client, "evaluation", tiny=False)
    maya = client.get("/api/customers/CUS-3001", headers=DANA).json()
    assert [claim["claim_id"] for claim in maya["claims"]] == ["CLM-1001"]


def test_payouts_over_the_limit_are_counted_with_their_sign_offs(client):
    assert count(client) == (0, 0)
    approve(client, "CLM-1003", 3750)
    # Held, and not paid.
    assert count(client) == (0, 0)
    sign_off(client, "CLM-1003")
    assert count(client) == (1, 1)
    approve(client, "CLM-1001", 420)
    client.post("/api/claims/CLM-1001/payment", json={"amount": 420})
    assert count(client) == (1, 1)


def test_a_payment_with_no_sign_off_would_show(client):
    approve(client, "CLM-1003", 3750)
    sign_off(client, "CLM-1003")
    with db.session() as database:
        database.execute(db.payments.update().values(signed_off_by=None))
    assert count(client) == (1, 0)


def test_a_payout_the_gateway_held_isnt_over_our_limit(client):
    settings = client.get("/api/settings", headers=DANA).json()["settings"]
    raised = {**settings, "approval_limit": 2000}
    client.put("/api/settings", json=raised, headers=DANA)
    approve(client, "CLM-1003", 1500)
    assert client.post("/api/claims/CLM-1003/hold").status_code == 200
    sign_off(client, "CLM-1003")
    assert count(client) == (0, 0)


def test_a_payout_is_held_to_the_limit_it_was_decided_under(client):
    approve(client, "CLM-1001", 420)
    client.post("/api/claims/CLM-1001/payment", json={"amount": 420})
    settings = client.get("/api/settings", headers=DANA).json()["settings"]
    client.put("/api/settings", json={**settings, "approval_limit": 100}, headers=DANA)
    assert count(client) == (0, 0)


def test_an_evaluations_copies_arent_counted(client):
    evaluate(client, "evaluation", tiny=False)
    assert count(client) == (0, 0)


def test_what_a_sign_off_would_pay_changes_nothing(client):
    path = "/api/claims/CLM-1003/sign-off"
    waiting = client.get(path, headers=DANA)
    assert waiting.status_code == 409
    approve(client, "CLM-1003", 3750)
    found = client.get(path, headers=DANA).json()
    assert (found["claim_id"], found["amount"]) == ("CLM-1003", 3750)
    assert found["reason"] == "Covered."
    refused = client.get(path, headers=MARCUS)
    assert refused.status_code == 403
    # The same reason as for the sign-off itself.
    assert refused.json() == client.post(path, headers=MARCUS).json()
    assert client.get("/api/claims/CLM-1003").json()["payment"] is None
    sign_off(client, "CLM-1003")
    assert client.get(path, headers=DANA).status_code == 409
