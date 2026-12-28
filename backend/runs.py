"""Dispatches: the claims each works, what they cost and how they ended."""

import json
from typing import Any

from sqlalchemy import Connection, Table, func, insert, select, update

from backend import db
from backend.models import (
    Dispatch,
    DispatchClaim,
    DispatchSummary,
    HeldPayout,
    Run,
    RunIn,
)


def totals(table: Table, amount: str) -> Any:
    """Each run's total for each of its claims, failed attempts included."""
    return (
        select(
            table.c.run_id, table.c.claim_id, func.sum(table.c[amount]).label(amount)
        )
        .group_by(table.c.run_id, table.c.claim_id)
        .subquery()
    )


def queue_to_work(database: Connection) -> list[str]:
    """The claims in progress and waiting, oldest submitted first."""
    c = db.claims
    rows = database.execute(
        select(c.c.claim_id, c.c.body)
        .where(c.c.status.in_(("in_progress", "waiting")))
        .order_by(c.c.position)
    )
    submitted = {row.claim_id: json.loads(row.body)["submitted_on"] for row in rows}
    return sorted(submitted, key=lambda claim_id: submitted[claim_id])


def create(database: Connection, body: RunIn) -> Run:
    """Create a run with the claims it will work."""
    values = {**body.model_dump(), "status": "running", "started_at": db.precise_now()}
    run_id = database.execute(
        insert(db.runs).values(**values).returning(db.runs.c.run_id)
    ).scalar_one()
    claim_ids = queue_to_work(database)
    if claim_ids:
        database.execute(
            insert(db.run_claims),
            [
                {"run_id": run_id, "claim_id": claim_id, "position": position}
                for position, claim_id in enumerate(claim_ids)
            ],
        )
    return Run(run_id=run_id, finished_at=None, **values)


def claim_ids(database: Connection, run_id: int) -> list[str]:
    rows = database.execute(
        select(db.run_claims.c.claim_id)
        .where(db.run_claims.c.run_id == run_id)
        .order_by(db.run_claims.c.position)
    )
    return list(rows.scalars())


def end(database: Connection, status: str, run_id: int | None = None) -> int:
    """Mark a run still running as ended, or every such run. Return how many."""
    running = db.runs.c.status == "running"
    which = running if run_id is None else running & (db.runs.c.run_id == run_id)
    return database.execute(
        update(db.runs).where(which).values(status=status, finished_at=db.precise_now())
    ).rowcount


def summarize(claims: list[DispatchClaim]) -> DispatchSummary:
    """Sum up where a dispatch's claims stand, from our records."""

    def decided(kind: str) -> int:
        return sum(claim.decision == kind for claim in claims)

    def standing(status: str) -> list[str]:
        return [claim.claim_id for claim in claims if claim.status == status]

    return DispatchSummary(
        approved=decided("approve"),
        declined=decided("decline"),
        referred=decided("refer"),
        held=[
            HeldPayout(claim_id=claim.claim_id, payout=claim.payout or 0)
            for claim in claims
            if claim.status == "awaiting_signoff"
        ],
        left_for_handler=standing("needs_handler"),
        in_progress=standing("in_progress"),
        waiting=standing("waiting"),
    )


def latest_dispatch(database: Connection) -> Dispatch | None:
    """Read the latest dispatch and its claims in one query, since the queue page
    asks for it every few seconds."""
    r, m, c, d = db.runs, db.run_claims, db.claims, db.decisions
    costs, times = totals(db.model_calls, "cost"), totals(db.work_periods, "seconds")
    latest = (
        select(func.max(r.c.run_id)).where(r.c.kind == "dispatch").scalar_subquery()
    )

    def for_claim(table: Any) -> Any:
        return (table.c.run_id == m.c.run_id) & (table.c.claim_id == m.c.claim_id)

    rows = (
        database.execute(
            select(
                *(column.label(f"run_{column.name}") for column in r.c),
                c.c.claim_id,
                c.c.status,
                c.c.body,
                d.c.decision,
                d.c.payout,
                func.coalesce(costs.c.cost, 0).label("cost"),
                func.coalesce(times.c.seconds, 0).label("seconds"),
            )
            .select_from(
                r.outerjoin(m, m.c.run_id == r.c.run_id)
                .outerjoin(c, c.c.claim_id == m.c.claim_id)
                .outerjoin(d, d.c.claim_id == m.c.claim_id)
                .outerjoin(costs, for_claim(costs))
                .outerjoin(times, for_claim(times))
            )
            .where(r.c.run_id == latest)
            .order_by(m.c.position)
        )
        .mappings()
        .all()
    )
    if not rows:
        return None
    claims = [
        DispatchClaim.model_validate(
            {**row, "summary": json.loads(row["body"])["summary"]}
        )
        for row in rows
        if row["claim_id"]
    ]
    run = {column.name: rows[0][f"run_{column.name}"] for column in r.c}
    return Dispatch(
        **run,
        claims=claims,
        summary=None if run["status"] == "running" else summarize(claims),
        cost=sum(claim.cost for claim in claims),
    )
