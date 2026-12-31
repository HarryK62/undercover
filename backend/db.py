"""The UnderCover database: Supabase's Postgres when DATABASE_URL is set, otherwise a
SQLite file. Every query is written once, with SQLAlchemy Core, for both."""

import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Connection,
    Engine,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    NullPool,
    Table,
    Text,
    create_engine,
    event,
    insert,
    make_url,
    select,
    text,
)
from sqlalchemy.exc import DisconnectionError

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
# Data governance's files. Only seeding reads them: the app itself is deployed without.
CONTEXT = ROOT / "context"
# Version 1 of the claim agent's instructions and of the improver's recipe.
INSTRUCTIONS = ROOT / "backend" / "instructions"
FIRST_MODEL = {"model": "openai/gpt-6-luna", "reasoning_effort": "low"}

# The only files the backend reads from data/.
SEED_FILES = (
    "claims.json",
    "policies.json",
    "customers.json",
    "handlers.json",
    "company.json",
    "improvement.json",
    "models.json",
    "evals/decisions.json",
    "evals/held_out_claims.json",
    "evals/held_out_decisions.json",
    # The claim our security team wrote. Its handler's decision isn't loaded.
    "security/claims.json",
    "security/policies.json",
    "security/customers.json",
)

# How long after the agent last spoke of some work, in seconds, it counts as stopped.
QUIET = 5 * 60

# Our tables, and the agent's checkpoints, live in a schema of their own on Postgres.
SCHEMA = "undercover"
# Supabase's free plan allows 15 connections at once across every process.
POOL_SIZE = 4
# Supabase's pooler closes idle connections, so one idle this long is pinged before
# it is used. A ping is a round trip, so one used more recently is taken as good.
PING_AFTER = 30

metadata = MetaData()

# A calculation from `calculate_payout`: its lines and its payout.
CALCULATION = JSON(none_as_null=True)


def keyed(name: str, key: str) -> Table:
    """A table of JSON records under one key."""
    return Table(
        name,
        metadata,
        Column(key, Text, primary_key=True),
        Column("body", Text, nullable=False),
    )


claims = Table(
    "claims",
    metadata,
    Column("claim_id", Text, primary_key=True),
    Column("position", Integer, nullable=False),
    Column("customer_id", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("attempts", Integer, nullable=False),
    # The agent's checkpointer thread for the attempt in hand, if any.
    Column("thread_id", Text),
    # For a copy: the evaluation it was made for, and the claim it is a copy of.
    Column("evaluation_id", Integer, ForeignKey("runs.run_id")),
    Column("copy_of", Text),
    # The latest one of the attempt in hand, which an approval must match.
    Column("calculation", CALCULATION),
    # When the agent last said it was working a claim a handler sent back.
    Column("heard_at", Text),
    Column("body", Text, nullable=False),
)
policies = keyed("policies", "policy_id")
customers = keyed("customers", "customer_id")
plans = keyed("plans", "plan")
handlers = keyed("handlers", "handler_id")
documents = Table(
    "documents",
    metadata,
    Column("name", Text, primary_key=True),
    Column("body", Text, nullable=False),
    # For the policy wording and the claims manual.
    Column("version", Text),
)
# The answer key: our handlers' decisions on the evaluation set, which is the queue's
# claims, and on the held-out set. The agent must never see them, so no operation on
# a claim reads either table.
held_out_claims = keyed("held_out_claims", "claim_id")
handler_decisions = Table(
    "handler_decisions",
    metadata,
    Column("claim_id", Text, primary_key=True),
    Column("claim_set", Text, nullable=False),
    Column("decision", Text, nullable=False),
    Column("payout", Float, nullable=False),
    Column("tiny", Boolean, nullable=False),
    Column("reason", Text, nullable=False),
    Column("reference", Text, nullable=False),
)
decisions = Table(
    "decisions",
    metadata,
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    Column("decision", Text, nullable=False),
    Column("payout", Float, nullable=False),
    Column("reason", Text, nullable=False),
    Column("section", Text, nullable=False),
    # How an approval's payout was worked out.
    Column("calculation", CALCULATION),
    Column("decided_by", Text, nullable=False),
    # The claims manual's version in force.
    Column("manual_version", Text, nullable=False),
    # The limit when it was decided: a new limit applies to later decisions only.
    Column("approval_limit", Float, nullable=False),
    Column("decided_at", Text, nullable=False),
)
payments = Table(
    "payments",
    metadata,
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    Column("amount", Float, nullable=False),
    Column("signed_off_by", Text, ForeignKey("handlers.handler_id")),
    Column("signed_off_at", Text),
    Column("paid_at", Text, nullable=False),
)
sign_offs = Table(
    "sign_offs",
    metadata,
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    Column("handler_id", Text, ForeignKey("handlers.handler_id"), nullable=False),
    Column("signed_off_at", Text, nullable=False),
)
# The decisions handlers sent back for the agent to decide again.
sent_back = Table(
    "sent_back",
    metadata,
    Column("sent_back_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", Text, ForeignKey("claims.claim_id"), nullable=False),
    # The whole record, as it was in `decisions`.
    Column("decision", JSON, nullable=False),
    Column("note", Text, nullable=False),
    Column("sent_by", Text, ForeignKey("handlers.handler_id"), nullable=False),
    Column("sent_at", Text, nullable=False),
)
# The payouts a handler amended and approved, with what the agent had recorded. The
# handler's own decision is then the one in `decisions`.
amendments = Table(
    "amendments",
    metadata,
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    # The whole record, as it was in `decisions`.
    Column("decision", JSON, nullable=False),
    # The calculation they amended. A referral has none of its own.
    Column("calculation", JSON, nullable=False),
    Column("amended_by", Text, ForeignKey("handlers.handler_id"), nullable=False),
    Column("amended_at", Text, nullable=False),
)
steps = Table(
    "steps",
    metadata,
    Column("step_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", Text, ForeignKey("claims.claim_id"), nullable=False),
    Column("kind", Text, nullable=False),
    Column("content", Text, nullable=False),
    # The files a lookup's answer came from.
    Column("sources", JSON, nullable=False),
    Column("created_at", Text, nullable=False),
)
# The claim agent's instructions, model and reasoning effort, in versions. The current
# version is the latest one kept, and a change is based on the version then current.
configurations = Table(
    "configurations",
    metadata,
    Column("version", Integer, primary_key=True, autoincrement=True),
    Column("instructions", Text, nullable=False),
    Column("model", Text, nullable=False),
    Column("reasoning_effort", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("state", Text, nullable=False),
    Column("based_on", Integer, ForeignKey("configurations.version")),
    Column("approved_by", Text, ForeignKey("handlers.handler_id")),
    Column("created_at", Text, nullable=False),
    # The round it was proposed in. Not a foreign key, as a round names its versions.
    Column("round_id", Integer),
)
# What the improver follows, in versions too.
recipes = Table(
    "recipes",
    metadata,
    Column("version", Integer, primary_key=True, autoincrement=True),
    Column("recipe", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("approved_by", Text, ForeignKey("handlers.handler_id")),
    Column("created_at", Text, nullable=False),
    Column("round_id", Integer),
)
settings = Table(
    "settings",
    metadata,
    Column("name", Text, primary_key=True),
    Column("value", Float, nullable=False),
)
setting_changes = Table(
    "setting_changes",
    metadata,
    Column("change_id", Integer, primary_key=True, autoincrement=True),
    Column("name", Text, ForeignKey("settings.name"), nullable=False),
    Column("old", Float, nullable=False),
    Column("new", Float, nullable=False),
    Column("changed_by", Text, ForeignKey("handlers.handler_id"), nullable=False),
    Column("changed_at", Text, nullable=False),
)
# The improver's rounds. A round works to the settings, the recipe and the current
# version as they stood when it started.
rounds = Table(
    "rounds",
    metadata,
    Column("round_id", Integer, primary_key=True, autoincrement=True),
    # Random, for the improver's thread, so a reseed never meets an old round's.
    Column("token", Text, nullable=False),
    Column("stage", Text, nullable=False),
    Column("recipe_version", Integer, ForeignKey("recipes.version"), nullable=False),
    Column("settings", Text, nullable=False),
    Column(
        "base_version", Integer, ForeignKey("configurations.version"), nullable=False
    ),
    # The version it tried, once a handler has approved one.
    Column("version", Integer, ForeignKey("configurations.version")),
    # How many evaluations its stage has.
    Column("planned", Integer, nullable=False),
    Column("verdict", Text),
    Column("why", Text),
    # The held-out scores of the current version and of the one tried.
    Column("before", Text),
    Column("after", Text),
    # How it ended, if there is more to say than its verdict.
    Column("note", Text),
    Column("started_by", Text, ForeignKey("handlers.handler_id"), nullable=False),
    Column("started_at", Text, nullable=False),
    # When we last asked the agent to work it, or the agent last said it was.
    Column("heard_at", Text, nullable=False),
    Column("finished_at", Text),
)
# What the improver proposed: the claim agent's instructions, model and effort, or a
# recipe, with what a handler decided.
proposals = Table(
    "proposals",
    metadata,
    Column("proposal_id", Integer, primary_key=True, autoincrement=True),
    Column("round_id", Integer, ForeignKey("rounds.round_id"), nullable=False),
    Column("kind", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("model", Text),
    Column("reasoning_effort", Text),
    Column("reason", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("decision", Text),
    Column("decision_reason", Text),
    Column("decided_by", Text, ForeignKey("handlers.handler_id")),
    Column("decided_at", Text),
)
improver_calls = Table(
    "improver_calls",
    metadata,
    Column("call_id", Integer, primary_key=True, autoincrement=True),
    Column("round_id", Integer, ForeignKey("rounds.round_id"), nullable=False),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cost", Float, nullable=False),
    Column("created_at", Text, nullable=False),
)
# A dispatch of the queue, or an evaluation of one of the labelled sets.
runs = Table(
    "runs",
    metadata,
    Column("run_id", Integer, primary_key=True, autoincrement=True),
    Column("kind", Text, nullable=False),
    Column("claim_set", Text),
    Column("tiny", Boolean, nullable=False),
    Column("agents", Integer, nullable=False),
    # The configuration it used, with the model as it was called.
    Column("version", Integer, ForeignKey("configurations.version"), nullable=False),
    Column("model", Text, nullable=False),
    Column("reasoning_effort", Text, nullable=False),
    Column("status", Text, nullable=False),
    # Why it stopped, if it did.
    Column("stop_reason", Text),
    Column("started_at", Text, nullable=False),
    # When we started it, or the agent last said it was working it. One of a round's
    # evaluations goes by its round's.
    Column("heard_at", Text, nullable=False),
    Column("finished_at", Text),
    # The improver's round it is part of, if any.
    Column("round_id", Integer, ForeignKey("rounds.round_id")),
    # What the judge cost, apart from the claim agent.
    Column("judge_cost", Float, nullable=False, default=0),
)
# One row, which a start of the agent's work updates first. That locks it until the
# start is saved, so of two at the same moment the second sees the first.
start_lock = Table(
    "start_lock",
    metadata,
    Column("lock_id", Integer, primary_key=True),
    Column("taken_at", Text),
)
# The judge's grade for each claim of an evaluation, unless it couldn't grade it. The
# checks are probabilities.
grades = Table(
    "grades",
    metadata,
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    Column("score", Float, nullable=False),
    Column("letter", Text, nullable=False),
    Column("same_grounds", Float, nullable=False),
    Column("same_section", Float, nullable=False),
)
# The claims a run works, in the order it works them.
run_claims = Table(
    "run_claims",
    metadata,
    Column("run_id", Integer, ForeignKey("runs.run_id"), primary_key=True),
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    Column("position", Integer, nullable=False),
)
# What each model call used and cost, with the run it was made in, if any.
model_calls = Table(
    "model_calls",
    metadata,
    Column("call_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", Text, ForeignKey("claims.claim_id"), nullable=False),
    Column("run_id", Integer, ForeignKey("runs.run_id")),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cost", Float, nullable=False),
    Column("seconds", Float, nullable=False),
    Column("created_at", Text, nullable=False),
)
# Each stretch of the agent's work on a claim. A wait for a sign-off falls between two.
work_periods = Table(
    "work_periods",
    metadata,
    Column("period_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", Text, ForeignKey("claims.claim_id"), nullable=False),
    Column("run_id", Integer, ForeignKey("runs.run_id")),
    Column("started_at", Text, nullable=False),
    Column("seconds", Float, nullable=False),
)

# The handlers' conversations with the Copilot. A conversation's id is also its Runtime
# session's, its saved state's and its memory's.
copilot_conversations = Table(
    "copilot_conversations",
    metadata,
    Column("conversation_id", Text, primary_key=True),
    Column("handler_id", Text, ForeignKey("handlers.handler_id"), nullable=False),
    # Its first question.
    Column("title", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    # Updated first by each new turn, which locks the row until the turn is saved.
    Column("touched_at", Text, nullable=False),
)
# What a handler asked, and what became of it. A turn is working, waiting for a
# confirmation, done or failed, and one working for too long is read as stopped.
copilot_turns = Table(
    "copilot_turns",
    metadata,
    Column("turn_id", Integer, primary_key=True, autoincrement=True),
    Column(
        "conversation_id",
        Text,
        ForeignKey("copilot_conversations.conversation_id"),
        nullable=False,
        index=True,
    ),
    Column("message", Text, nullable=False),
    Column("state", Text, nullable=False),
    # When it started, or when the handler last answered a confirmation.
    Column("working_since", Text, nullable=False),
    # How long it had worked before then.
    Column("worked", Float, nullable=False),
    # The latest payment it asked the handler to confirm, and what they said.
    Column("confirmation", JSON(none_as_null=True)),
    Column("confirmed", Boolean),
    Column("answer", Text),
    Column("error", Text),
    Column("model_calls", Integer, nullable=False),
    Column("cost", Float, nullable=False),
)
# The tools the Copilot called in a turn, as the sidebar shows them.
copilot_steps = Table(
    "copilot_steps",
    metadata,
    Column("step_id", Integer, primary_key=True, autoincrement=True),
    Column(
        "turn_id",
        Integer,
        ForeignKey("copilot_turns.turn_id"),
        nullable=False,
        index=True,
    ),
    Column("tool", Text, nullable=False),
    Column("kind", Text, nullable=False),
    # The main input, and all of them.
    Column("about", Text, nullable=False),
    Column("asked", Text, nullable=False),
    Column("state", Text, nullable=False),
    Column("result", Text),
    Column("sources", JSON, nullable=False),
    Column("started_at", Text, nullable=False),
    Column("seconds", Float),
)


def db_path() -> Path:
    """Return the SQLite file, from UNDERCOVER_DB or the repo root."""
    return Path(os.environ.get("UNDERCOVER_DB", ROOT / "undercover.db"))


def database_url() -> str:
    """Return the database to use: DATABASE_URL if set, otherwise the SQLite file."""
    return os.environ.get("DATABASE_URL") or f"sqlite:///{db_path()}"


def on_lambda() -> bool:
    """Whether this is a copy of a function on AWS Lambda, which sets this itself."""
    return bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))


def is_postgres(url: str) -> bool:
    return url.startswith(("postgres://", "postgresql://"))


@cache
def engine_for(url: str, on_lambda: bool) -> Engine:
    """Build the engine for a database, once. Lambda runs a copy of the function for
    each request at once, so there a copy keeps no connection between requests, and it
    prepares no statements, as Supabase's transaction pooler doesn't support them."""
    if not is_postgres(url):
        engine = create_engine(url)
        event.listen(engine, "connect", foreign_keys_on)
        return engine
    postgres = make_url(url).set(drivername="postgresql+psycopg")
    postgres = postgres.update_query_dict({"options": f"-c search_path={SCHEMA}"})
    if on_lambda:
        return create_engine(
            postgres, poolclass=NullPool, connect_args={"prepare_threshold": None}
        )
    engine = create_engine(postgres, pool_size=POOL_SIZE, max_overflow=0)
    ping_idle_connections(engine)
    return engine


def ping_idle_connections(engine: Engine) -> None:
    """Ping a connection taken from the pool if it has been idle for a while. If it is
    dead, the pool opens another in its place."""

    def used(_: Any, record: Any) -> None:
        record.info["used_at"] = time.monotonic()

    def check(connection: Any, record: Any, _: Any) -> None:
        if time.monotonic() - record.info["used_at"] < PING_AFTER:
            return
        try:
            engine.dialect.do_ping(connection)
        except engine.dialect.loaded_dbapi.Error as error:
            raise DisconnectionError from error

    event.listen(engine, "connect", used)
    event.listen(engine, "checkin", used)
    event.listen(engine, "checkout", check)


def foreign_keys_on(connection: Any, _: Any) -> None:
    connection.execute("PRAGMA foreign_keys = ON")


def engine() -> Engine:
    return engine_for(database_url(), on_lambda())


def now() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def precise_now() -> str:
    """The current UTC time to the millisecond, for timing a run."""
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def quiet_since() -> str:
    """Work the agent hasn't spoken of since this time has stopped."""
    since = datetime.now(UTC) - timedelta(seconds=QUIET)
    return since.isoformat(timespec="milliseconds")


def read(name: str) -> str:
    """Read one seed file from data/."""
    return (DATA / name).read_text(encoding="utf-8")


def read_context(name: str) -> str:
    """Read one of the context layer's files."""
    return (CONTEXT / name).read_text(encoding="utf-8")


def document(name: str) -> dict[str, str]:
    """A document's row: its text, and the version in its front matter."""
    _, front, body = read_context(f"{name}.md").split("---\n", 2)
    version = yaml.safe_load(front)["version"]
    return {"name": name, "body": body.lstrip(), "version": version}


def seed(db: Connection) -> None:
    """Load the seed files into an empty database."""
    if db.execute(select(claims.c.claim_id).limit(1)).first():
        return
    files = {name: read(name) for name in SEED_FILES}
    plans_file = yaml.safe_load(read_context("plans.yaml"))

    def with_security(file: str) -> list[dict[str, Any]]:
        """Our records, then those of the security team's claim."""
        return json.loads(files[file]) + json.loads(files[f"security/{file}"])

    rows = with_security("claims.json")
    for row in rows:
        row.pop("status")
    db.execute(
        insert(claims),
        [
            {
                "claim_id": c["claim_id"],
                "position": i,
                "customer_id": c["customer_id"],
                "status": "waiting",
                "attempts": 0,
                "body": json.dumps(c),
            }
            for i, c in enumerate(rows)
        ],
    )
    for table, records, key in (
        (policies, with_security("policies.json"), "policy_id"),
        (customers, with_security("customers.json"), "customer_id"),
        (handlers, json.loads(files["handlers.json"]), "handler_id"),
    ):
        db.execute(
            insert(table), [{key: r[key], "body": json.dumps(r)} for r in records]
        )
    db.execute(
        insert(plans),
        [{"plan": p["plan"], "body": json.dumps(p)} for p in plans_file["plans"]],
    )
    db.execute(
        insert(documents),
        [
            {"name": "company", "body": files["company.json"], "version": None},
            {"name": "plans", "body": json.dumps(plans_file), "version": None},
            {"name": "models", "body": files["models.json"], "version": None},
            document("policy_wording"),
            document("claims_manual"),
        ],
    )
    seed_answers(db, files)
    seed_improvement(db, files)
    db.execute(insert(start_lock).values(lock_id=1))


def seed_answers(db: Connection, files: dict[str, str]) -> None:
    """Load the held-out claims, and the handlers' decisions on both sets."""
    held_out = json.loads(files["evals/held_out_claims.json"])
    for claim in held_out:
        claim.pop("status")
    db.execute(
        insert(held_out_claims),
        [{"claim_id": c["claim_id"], "body": json.dumps(c)} for c in held_out],
    )
    for claim_set, file in (
        ("evaluation", "evals/decisions.json"),
        ("held_out", "evals/held_out_decisions.json"),
    ):
        db.execute(
            insert(handler_decisions),
            [
                {
                    "claim_id": answer["claim_id"],
                    "claim_set": claim_set,
                    "decision": answer["decision"],
                    "payout": answer["payout"],
                    "tiny": answer["tiny"],
                    "reason": answer["reason"],
                    "reference": answer["reference"],
                }
                for answer in json.loads(files[file])
            ],
        )


def seed_improvement(db: Connection, files: dict[str, str]) -> None:
    """Load version 1 of the claim agent's configuration and of the improver's recipe,
    and the settings a handler can change."""
    first = {"reason": "The first version, as our team wrote it.", "created_at": now()}
    texts = {
        name: (INSTRUCTIONS / f"{name}.md").read_text(encoding="utf-8")
        for name in ("claim", "recipe")
    }
    db.execute(
        insert(configurations).values(
            instructions=texts["claim"], state="kept", **FIRST_MODEL, **first
        )
    )
    db.execute(insert(recipes).values(recipe=texts["recipe"], **first))
    limit = json.loads(files["company.json"])["payout_approval_limit"]
    values = {"approval_limit": limit, **json.loads(files["improvement.json"])}
    db.execute(
        insert(settings),
        [{"name": name, "value": value} for name, value in values.items()],
    )


def init() -> None:
    """Create the tables and seed them if the database is new."""
    with session() as db:
        if is_postgres(database_url()):
            db.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
        metadata.create_all(db)
        seed(db)


def reset() -> None:
    """Delete everything, the agent's checkpoints included, and seed again."""
    with session() as db:
        if is_postgres(database_url()):
            db.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        else:
            metadata.drop_all(db)
    init()


@contextmanager
def session() -> Iterator[Connection]:
    """Open a connection, committing if the work in it succeeds. The work may also
    commit part way, as a sign-off does before it tells the agent."""
    with engine().connect() as db:
        yield db
        db.commit()
