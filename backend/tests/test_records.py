import json

from fastapi.testclient import TestClient
from sqlalchemy import update

from backend import db
from backend.main import app


def test_a_backend_serves_the_records_of_its_own_database(
    client, tmp_path, monkeypatch
):
    before = client.get("/api/handlers").json()
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "other.db"))
    db.init()
    renamed = {**before[0], "name": "Sam Okoro"}
    with db.session() as database:
        database.execute(
            update(db.handlers)
            .where(db.handlers.c.handler_id == before[0]["handler_id"])
            .values(body=json.dumps(renamed))
        )
    with TestClient(app) as other:
        assert other.get("/api/handlers").json() == [renamed, *before[1:]]


def test_the_answer_key_isnt_kept_in_memory(client):
    kept = repr(app.state.records)
    answers = json.loads(db.read("evals/decisions.json"))
    held_out = json.loads(db.read("evals/held_out_claims.json"))
    assert not any(answer["reason"] in kept for answer in answers)
    assert not any(claim["claim_id"] in kept for claim in held_out)
