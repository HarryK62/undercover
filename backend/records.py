"""What never changes while the backend runs, kept in memory: on Supabase each read is
a round trip, and the claim agents read the documents and policies all the time. Only
`npm run seed` changes these, and the app is stopped for that."""

import json
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Request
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


def load(database: Connection) -> Records:
    def bodies(table: Table) -> dict[str, str]:
        key = table.primary_key.columns[0]
        rows = database.execute(select(key, table.c.body).order_by(key))
        return {row[0]: row[1] for row in rows}

    def parsed(table: Table) -> Bodies:
        return {key: json.loads(body) for key, body in bodies(table).items()}

    return Records(
        policies=parsed(db.policies),
        customers=parsed(db.customers),
        plans=parsed(db.plans),
        handlers=parsed(db.handlers),
        documents=bodies(db.documents),
    )


async def known_records(request: Request) -> Records:
    return request.app.state.records


Known = Annotated[Records, Depends(known_records)]
