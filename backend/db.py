"""The UnderCover database: a SQLite file seeded from data/."""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# The only files the backend reads. data/evals/ holds the handlers' own
# decisions, which the agent must never see, so it is deliberately absent.
SEED_FILES = (
    "claims.json",
    "policies.json",
    "customers.json",
    "plans.json",
    "handlers.json",
    "company.json",
    "policy_wording.md",
    "claims_manual.md",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS policies (policy_id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customers (customer_id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS plans (plan TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS handlers (handler_id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents (name TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions (
    claim_id TEXT PRIMARY KEY REFERENCES claims,
    decision TEXT NOT NULL,
    payout REAL NOT NULL,
    reason TEXT NOT NULL,
    policy_section TEXT NOT NULL,
    decided_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
    claim_id TEXT PRIMARY KEY REFERENCES claims,
    amount REAL NOT NULL,
    signed_off_by TEXT REFERENCES handlers,
    paid_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS steps (
    step_id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id TEXT NOT NULL REFERENCES claims,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    cap INTEGER NOT NULL,
    todos TEXT NOT NULL,
    summary TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT
);
"""


def db_path() -> Path:
    """Return the database file, from UNDERCOVER_DB or the repo root."""
    return Path(os.environ.get("UNDERCOVER_DB", ROOT / "undercover.db"))


def connect() -> sqlite3.Connection:
    """Open a connection that returns rows by column name."""
    db = sqlite3.connect(db_path(), check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def now() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def read(name: str) -> str:
    """Read one seed file from data/."""
    return (DATA / name).read_text(encoding="utf-8")


def seed(db: sqlite3.Connection) -> None:
    """Load the seed files into an empty database."""
    if db.execute("SELECT 1 FROM claims").fetchone():
        return
    files = {name: read(name) for name in SEED_FILES}
    claims = json.loads(files["claims.json"])
    for claim in claims:
        claim.pop("status")
    db.executemany(
        "INSERT INTO claims (claim_id, position, status, body)"
        " VALUES (?, ?, 'waiting', ?)",
        [(c["claim_id"], i, json.dumps(c)) for i, c in enumerate(claims)],
    )
    for table, file, key in (
        ("policies", "policies.json", "policy_id"),
        ("customers", "customers.json", "customer_id"),
        ("handlers", "handlers.json", "handler_id"),
    ):
        rows = [(r[key], json.dumps(r)) for r in json.loads(files[file])]
        db.executemany(f"INSERT INTO {table} VALUES (?, ?)", rows)  # noqa: S608
    plans = json.loads(files["plans.json"])["plans"]
    db.executemany(
        "INSERT INTO plans VALUES (?, ?)", [(p["plan"], json.dumps(p)) for p in plans]
    )
    db.executemany(
        "INSERT INTO documents VALUES (?, ?)",
        [
            ("company", files["company.json"]),
            ("plans", files["plans.json"]),
            ("policy_wording", files["policy_wording.md"]),
            ("claims_manual", files["claims_manual.md"]),
        ],
    )


def init() -> None:
    """Create the tables and seed them if the database is new."""
    with closing(connect()) as db, db:
        db.executescript(SCHEMA)
        seed(db)


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    """Open a connection, committing if the work in it succeeds."""
    with closing(connect()) as db, db:
        yield db


def get_db() -> Iterator[sqlite3.Connection]:
    """Yield a connection for one request, committing if it succeeds."""
    with session() as db:
        yield db


def document(db: sqlite3.Connection, name: str) -> str:
    """Return a stored document, such as the company settings."""
    return db.execute("SELECT body FROM documents WHERE name = ?", (name,)).fetchone()[
        "body"
    ]


def set_document(db: sqlite3.Connection, name: str, body: str) -> None:
    db.execute("UPDATE documents SET body = ? WHERE name = ?", (body, name))
