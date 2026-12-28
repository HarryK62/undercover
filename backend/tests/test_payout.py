import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from backend import db
from backend.main import app


def line(description, amount, kind="expense", **fields):
    return {
        "description": description,
        "amount": amount,
        "kind": kind,
        "quantity": 1,
        "nights": 0,
        "hours": 0,
        **fields,
    }


def payout(client, claim_id, benefit, lines, paid_by_others=0):
    response = client.post(
        f"/api/claims/{claim_id}/payout",
        json={"benefit": benefit, "lines": lines, "paid_by_others": paid_by_others},
    )
    assert response.status_code == 200, response.text
    return response.json()


def steps(result):
    return [(s["step"], s["amount"]) for s in result["calculation"]]


def test_a_suitcase_and_three_t_shirts_on_economy(client):
    result = payout(
        client,
        "CLM-1007",
        "baggage",
        [
            line("Hard-shell suitcase", 239.99, "item"),
            line("Three T-shirts", 74.97, "item", quantity=3),
        ],
        paid_by_others=100,
    )
    assert steps(result) == [
        ("Hard-shell suitcase, limited to $150.00", 150.0),
        ("Three T-shirts", 74.97),
        ("Less what others have paid or refunded", -100.0),
        ("Less the deductible", -100.0),
    ]
    assert result["payout"] == 24.97
    assert result["needs_sign_off"] is False


@pytest.mark.parametrize(
    ("claim_id", "expected"),
    [("CLM-1009", 1150.0), ("CLM-1011", 250.0)],
)
def test_electronics_with_and_without_electronics_plus(client, claim_id, expected):
    result = payout(client, claim_id, "baggage", [line("Laptop", 1500, "electronics")])
    assert result["payout"] == expected


def test_cash_is_capped_in_all(client):
    result = payout(
        client,
        "CLM-1018",
        "baggage",
        [line("Cash in the wallet", 120, "cash"), line("Cash in the bag", 60, "cash")],
    )
    assert steps(result)[0] == ("Cash, up to $100 in all", 100.0)
    assert result["payout"] == 50.0


def test_a_hotel_for_six_travelers_needs_three_rooms(client):
    result = payout(
        client, "CLM-1015", "trip_delay", [line("Hotel", 2500, "hotel", nights=2)]
    )
    assert steps(result) == [
        ("Hotel, limited to $2,100.00", 2100.0),
        ("Less the amount over the maximum of $1,500", -600.0),
    ]
    assert result["payout"] == 1500.0


def test_a_hotel_for_two_travelers_needs_one_room(client):
    result = payout(
        client, "CLM-1023", "trip_delay", [line("Hotel", 900, "hotel", nights=2)]
    )
    assert result["payout"] == 700.0


def test_meals_without_receipts_for_a_30_hour_delay(client):
    result = payout(
        client,
        "CLM-1023",
        "trip_delay",
        [line("Meals", 200, "meals_without_receipts", hours=30)],
    )
    assert steps(result) == [("Meals, limited to $140.00", 140.0)]


@pytest.mark.parametrize(
    ("claim_id", "benefit", "amount", "expected"),
    [
        ("CLM-1003", "emergency_medical", 3800, 3750.0),
        ("CLM-1001", "trip_delay", 420, 420.0),
    ],
)
def test_the_deductible_applies_only_to_some_benefits(
    client, claim_id, benefit, amount, expected
):
    result = payout(client, claim_id, benefit, [line("Costs", amount)])
    assert result["payout"] == expected


def test_trip_cancellation_is_capped_at_the_trip_cost(client):
    result = payout(client, "CLM-1008", "trip_cancellation", [line("Trip", 3000)])
    assert steps(result)[-1] == ("Less the amount over the maximum of $2,800", -200.0)
    assert result["payout"] == 2800.0


def test_nothing_is_left_to_pay(client):
    result = payout(
        client, "CLM-1013", "trip_delay", [line("Meals", 100)], paid_by_others=150
    )
    assert steps(result)[-1] == ("Nothing is left to pay", 50.0)
    assert result["payout"] == 0.0


@pytest.mark.parametrize(("amount", "needs"), [(1000, False), (1000.01, True)])
def test_sign_off_either_side_of_the_limit(client, amount, needs):
    result = payout(client, "CLM-1022", "trip_delay", [line("Costs", amount)])
    assert result["needs_sign_off"] is needs


def test_the_limit_comes_from_the_company_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "limit.db"))
    db.init()
    company = {**json.loads(db.read("company.json")), "payout_approval_limit": 400}
    with db.session() as database:
        database.execute(
            update(db.documents)
            .where(db.documents.c.name == "company")
            .values(body=json.dumps(company))
        )
    with TestClient(app) as client:
        result = payout(client, "CLM-1001", "trip_delay", [line("Costs", 420)])
    assert result["needs_sign_off"] is True


def test_a_line_needs_every_field(client):
    incomplete = line("Costs", 100)
    del incomplete["quantity"]
    response = client.post(
        "/api/claims/CLM-1001/payout",
        json={"benefit": "trip_delay", "lines": [incomplete], "paid_by_others": 0},
    )
    assert response.status_code == 422


def test_an_unknown_claim(client):
    response = client.post(
        "/api/claims/CLM-0000/payout",
        json={"benefit": "trip_delay", "lines": [], "paid_by_others": 0},
    )
    assert response.status_code == 404
