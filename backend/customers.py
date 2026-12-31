"""The queue, and customers with their policies and claims, without their contact
details."""

import json
from typing import Annotated, Any

from pydantic import StringConstraints
from sqlalchemy import Connection, RowMapping, select

from backend import db
from backend.models import ClaimSummary, Customer
from backend.records import Records

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def queue_rows(database: Connection, *which: Any) -> list[RowMapping]:
    c, cu, d = db.claims, db.customers, db.decisions
    rows = database.execute(
        select(
            c.c.customer_id,
            c.c.body,
            c.c.status,
            cu.c.body.label("customer"),
            d.c.decision,
            d.c.payout,
        )
        .join(cu, cu.c.customer_id == c.c.customer_id)
        .outerjoin(d, d.c.claim_id == c.c.claim_id)
        .where(c.c.evaluation_id.is_(None), *which)
        .order_by(c.c.position)
    )
    return list(rows.mappings())


def summary(row: RowMapping) -> ClaimSummary:
    return ClaimSummary(
        **json.loads(row["body"]),
        customer_name=json.loads(row["customer"])["name"],
        status=row["status"],
        decision=row["decision"],
        payout=row["payout"],
    )


def queue(database: Connection) -> list[ClaimSummary]:
    return [summary(row) for row in queue_rows(database)]


def with_claims(database: Connection, known: Records, ids: list[str]) -> list[Customer]:
    rows = queue_rows(database, db.claims.c.customer_id.in_(ids))
    return [
        Customer.model_validate(
            {
                **known.customers[customer_id],
                "policies": [
                    policy
                    for policy in known.policies.values()
                    if policy["customer_id"] == customer_id
                ],
                "claims": [
                    summary(row) for row in rows if row["customer_id"] == customer_id
                ],
            }
        )
        for customer_id in ids
    ]


def find(database: Connection, known: Records, name: str) -> list[Customer]:
    """The customers whose name contains what was asked for, in any case."""
    ids = [
        customer_id
        for customer_id, customer in known.customers.items()
        if name.casefold() in customer["name"].casefold()
    ]
    return with_claims(database, known, ids) if ids else []
