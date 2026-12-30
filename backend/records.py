"""What never changes while the backend runs, kept in memory: on Supabase each read is
a round trip, and the claim agents read the documents and policies all the time. Only
`npm run seed` changes these, and the app is stopped for that."""

import json
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import Connection, Table, select

from backend import db

Bodies = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class Records:
    policies: Bodies
    customers: Bodies
    plans: Bodies
    handlers: Bodies
    # The policy wording, the claims manual, and the plans, models and company files.
    documents: dict[str, str]
    # The versions of the wording and the manual.
    versions: dict[str, str]


def load(database: Connection) -> Records:
    def bodies(table: Table) -> dict[str, str]:
        key = table.primary_key.columns[0]
        rows = database.execute(select(key, table.c.body).order_by(key))
        return {row[0]: row[1] for row in rows}

    def parsed(table: Table) -> Bodies:
        return {key: json.loads(body) for key, body in bodies(table).items()}

    d = db.documents.c
    documents = database.execute(select(d.name, d.body, d.version)).all()
    return Records(
        policies=parsed(db.policies),
        customers=parsed(db.customers),
        plans=parsed(db.plans),
        handlers=parsed(db.handlers),
        documents={name: body for name, body, _ in documents},
        versions={name: version for name, _, version in documents if version},
    )


def load_new() -> Records:
    with db.session() as database:
        return load(database)


async def known_records(request: Request) -> Records:
    """The records, read when first needed if there was no startup hook to do it."""
    state = request.app.state
    if not hasattr(state, "records"):
        state.records = await run_in_threadpool(load_new)
    return state.records


Known = Annotated[Records, Depends(known_records)]
