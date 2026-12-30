"""Runs written straight to the records, as the app creates them, for tests that aren't
about starting one."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from backend import configuration, db, runs
from backend.models import RunIn, RunKind


def make_run(kind: RunKind = "dispatch", claim_set=None, tiny=False, agents=3):
    body = RunIn(
        kind=kind, claim_set=claim_set, tiny=tiny, agents=agents, round_id=None
    )
    with db.session() as database:
        used = configuration.current(database)
        return runs.create(database, body, used).model_dump()


def go_quiet(minutes=6):
    """Every run and round was last heard from this long ago."""
    then = datetime.now(UTC) - timedelta(minutes=minutes)
    with db.session() as database:
        for table in (db.runs, db.rounds):
            database.execute(update(table).values(heard_at=then.isoformat()))
