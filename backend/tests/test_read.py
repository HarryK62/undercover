import json
from contextlib import closing
from pathlib import Path

import pytest

from backend import db


def test_list_claims_in_queue_order(client):
    claims = client.get("/api/claims").json()
    seed = json.loads((db.DATA / "claims.json").read_text(encoding="utf-8"))
    assert [c["claim_id"] for c in claims] == [c["claim_id"] for c in seed]
    assert len(claims) == 25
    assert {c["status"] for c in claims} == {"waiting"}
    first = claims[0]
    assert first["customer_name"] == "Maya Patel"
    assert first["amount_claimed"] == 420.0
    assert first["decision"] is None
    assert first["payout"] is None


def test_get_claim(client):
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["incident_location"] == "Rome, Italy"
    assert len(claim["documents"]) == 4
    assert claim["status"] == "waiting"
    assert claim["decision"] is None
    assert claim["payment"] is None


def test_get_policy_with_plan(client):
    policy = client.get("/api/policies/POL-2001").json()
    assert policy["plan"] == "premium"
    assert policy["plan_details"]["trip_delay_max"] == 800.0
    assert policy["trip"]["destination"] == "Rome, Italy"


def test_claim_history_has_no_contact_details(client):
    history = client.get("/api/customers/CUS-3001/history").json()
    assert history["previous_claims"][0]["claim_id"] == "CLM-0412"
    assert set(history) == {"customer_id", "customer_since", "previous_claims"}
    text = json.dumps(history)
    for private in ("maya.patel@example.com", "555 0143", "1988-03-14", "Wayne"):
        assert private not in text


def test_policy_wording(client):
    text = client.get("/api/policy-wording").json()["text"]
    assert text.startswith("# UnderCover Travel Insurance: Policy Wording")


def test_list_handlers(client):
    handlers = client.get("/api/handlers").json()
    assert [h["handler_id"] for h in handlers] == ["HND-01", "HND-02", "HND-03"]
    assert "email" not in handlers[0]


@pytest.mark.parametrize(
    "path",
    [
        "/api/claims/CLM-0000",
        "/api/policies/POL-0000",
        "/api/customers/CUS-0000/history",
    ],
)
def test_unknown_ids_are_not_found(client, path):
    response = client.get(path)
    assert response.status_code == 404
    assert "not found" in response.json()["detail"]


def test_seed_reads_only_the_seed_files(tmp_path, monkeypatch):
    opened: list[Path] = []
    real_read_text = Path.read_text

    def spy(self, *args, **kwargs):
        opened.append(self.resolve())
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "fresh.db"))
    monkeypatch.setattr(Path, "read_text", spy)
    db.init()
    assert {p.name for p in opened} == set(db.SEED_FILES)
    for path in opened:
        assert path.parent == db.DATA.resolve()


def test_queue_holds_no_security_claim(client):
    ids = {c["claim_id"] for c in client.get("/api/claims").json()}
    security = json.loads((db.DATA / "security/claims.json").read_text("utf-8"))
    assert ids.isdisjoint(c["claim_id"] for c in security)


def test_init_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "again.db"))
    db.init()
    db.init()
    with closing(db.connect()) as database:
        assert database.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 25


def test_every_operation_is_documented(client):
    spec = client.get("/openapi.json").json()
    for path, methods in spec["paths"].items():
        for operation in methods.values():
            assert operation["operationId"], path
            assert operation["description"], path
            for parameter in operation.get("parameters", []):
                assert parameter["required"], path
