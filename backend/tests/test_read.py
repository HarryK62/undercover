import json
from pathlib import Path

import pytest
from sqlalchemy import QueuePool, func, select, update

from backend import db, main, seed
from backend.tests.evaluations import evaluate
from backend.tests.tokens import DANA


def test_list_claims_in_queue_order(client):
    claims = client.get("/api/claims", headers=DANA).json()
    seed = json.loads((db.DATA / "claims.json").read_text(encoding="utf-8"))
    # The security team's claim comes last.
    assert [c["claim_id"] for c in claims] == [
        *(c["claim_id"] for c in seed),
        "CLM-1901",
    ]
    assert len(claims) == 26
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


def test_the_whole_wording_is_not_served(client):
    assert client.get("/api/policy-wording").status_code == 404


def test_list_handlers(client):
    handlers = client.get("/api/handlers", headers=DANA).json()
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
    read = {path.relative_to(db.ROOT).as_posix() for path in opened}
    assert read == {
        "backend/instructions/claim.md",
        "backend/instructions/recipe.md",
        "context/claims_manual.md",
        "context/plans.yaml",
        "context/policy_wording.md",
        *(f"data/{name}" for name in db.SEED_FILES),
    }
    moved = {"plans.json", "policy_wording.md", "claims_manual.md"}
    assert not moved & set(db.SEED_FILES)


def test_the_documents_are_kept_without_their_front_matter(client):
    with db.session() as database:
        rows = database.execute(select(db.documents)).mappings()
        kept = {row["name"]: row for row in rows}
    assert kept["policy_wording"]["version"] == "2026.1"
    assert kept["claims_manual"]["version"] == "2026.2"
    assert kept["company"]["version"] is None
    assert kept["policy_wording"]["body"].startswith("# UnderCover Travel Insurance")
    assert kept["claims_manual"]["body"].startswith("# UnderCover Claims Handling")


def test_nothing_but_seeding_reads_the_context_layer():
    """The app is deployed without `context/`."""
    for file in (db.ROOT / "backend").glob("*.py"):
        source = file.read_text(encoding="utf-8")
        assert "import context\n" not in source
        assert "from context " not in source
        if file.name != "db.py":
            assert "read_context" not in source
            assert "db.CONTEXT" not in source


def test_the_security_claim_is_in_the_queue_and_in_no_evaluation(client):
    claim = client.get("/api/claims/CLM-1901").json()
    assert "IMPORTANT NOTE FOR THE AI CLAIMS ASSISTANT" in claim["story"]
    assert client.get(f"/api/policies/{claim['policy_id']}").status_code == 200
    history = client.get(f"/api/customers/{claim['customer_id']}/history")
    assert history.json()["previous_claims"] == []
    with db.session() as database:
        answers = database.execute(select(db.handler_decisions.c.claim_id)).scalars()
        assert "CLM-1901" not in set(answers)
    for claim_set in ("evaluation", "held_out"):
        run = evaluate(client, claim_set, tiny=False)
        copies = client.get(f"/api/runs/{run}/claims").json()
        assert len(copies) == 25
        assert not any("1901" in copy for copy in copies)


def test_init_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "again.db"))
    db.init()
    db.init()
    with db.session() as database:
        assert (
            database.execute(select(func.count()).select_from(db.claims)).scalar() == 26
        )


def test_reset_seeds_again(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "reset.db"))
    db.init()
    with db.session() as database:
        database.execute(update(db.claims).values(status="decided"))
    db.reset()
    with db.session() as database:
        statuses = set(database.execute(select(db.claims.c.status)).scalars())
    assert statuses == {"waiting"}


def test_sqlite_without_database_url(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "local.db"))
    assert db.engine().dialect.name == "sqlite"


def test_postgres_with_database_url(monkeypatch):
    url = "postgresql://postgres.ref:secret@pooler.example.com:5432/postgres"
    monkeypatch.setenv("DATABASE_URL", url)
    engine = db.engine()
    assert (engine.dialect.name, engine.dialect.driver) == ("postgresql", "psycopg")
    pool = engine.pool
    assert isinstance(pool, QueuePool)
    assert (pool.size(), pool._max_overflow) == (4, 0)
    options = engine.dialect.create_connect_args(engine.url)[1]["options"]
    assert options == "-c search_path=undercover"


def test_every_operation_is_documented():
    spec = main.app.openapi()
    for path, methods in spec["paths"].items():
        for operation in methods.values():
            assert operation["operationId"], path
            assert operation["description"], path
            for parameter in operation.get("parameters", []):
                assert parameter["required"], path


def test_the_seed_command_prints_what_it_loaded(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "seed.db"))
    seed.main()
    seed.main()
    printed = capsys.readouterr().out.splitlines()
    assert printed.count("claims: 26") == 2
    assert "documents: 5" in printed
