"""Dispatches and evaluations: the claims each works, what they cost and how they
ended."""

import json
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy import (
    Connection,
    RowMapping,
    Table,
    exists,
    func,
    insert,
    literal,
    select,
    update,
)

from backend import db, scoring
from backend.judge import Explanation, Graded
from backend.models import (
    Averages,
    ClaimSet,
    Configuration,
    Dispatch,
    DispatchClaim,
    DispatchSummary,
    Evaluation,
    EvaluationClaim,
    EvaluationSummary,
    FinishIn,
    HeldPayout,
    ModelCallIn,
    PayoutsOverLimit,
    Run,
    RunIn,
    RunStatus,
)
from backend.requests import gone


def totals(table: Table, **amounts: str) -> Any:
    """Each run's totals for each of its claims, failed attempts included, under the
    names given."""
    return (
        select(
            table.c.run_id,
            table.c.claim_id,
            *(func.sum(table.c[c]).label(name) for name, c in amounts.items()),
        )
        .group_by(table.c.run_id, table.c.claim_id)
        .subquery()
    )


def run_columns() -> list[Any]:
    """A run's columns, named so they can be read beside a claim's."""
    return [column.label(f"run_{column.name}") for column in db.runs.c]


def run_of(row: RowMapping) -> dict[str, Any]:
    return {column.name: row[f"run_{column.name}"] for column in db.runs.c}


def queue_to_work(database: Connection) -> list[str]:
    """The claims in progress, waiting and sent back, oldest submitted first, but for
    those the agent is working after a handler's answer."""
    c = db.claims
    quiet = c.c.heard_at.is_(None) | (c.c.heard_at < db.quiet_since())
    to_work = c.c.status.in_(("waiting", "sent_back")) | (
        (c.c.status == "in_progress") & quiet
    )
    rows = database.execute(
        select(c.c.claim_id, c.c.body)
        .where(to_work, c.c.evaluation_id.is_(None))
        .order_by(c.c.position)
    )
    submitted = {row.claim_id: json.loads(row.body)["submitted_on"] for row in rows}
    return sorted(submitted, key=lambda claim_id: submitted[claim_id])


def copy_claims(database: Connection, body: RunIn, run_id: int) -> list[str]:
    """Copy a labelled set's claims for an evaluation, oldest submitted first. Each
    copy has an id of its own, in its record too."""
    answers = db.handler_decisions
    source = db.held_out_claims if body.claim_set == "held_out" else db.claims
    wanted = (
        select(source.c.body)
        .join(answers, answers.c.claim_id == source.c.claim_id)
        .where(answers.c.claim_set == body.claim_set)
        .order_by(source.c.claim_id)
    )
    if body.tiny:
        wanted = wanted.where(answers.c.tiny)
    records = [json.loads(text) for text in database.execute(wanted).scalars()]
    copies = [
        {
            "claim_id": f"EV{run_id}-{record['claim_id']}",
            "position": position,
            "customer_id": record["customer_id"],
            "status": "waiting",
            "attempts": 0,
            "evaluation_id": run_id,
            "copy_of": record["claim_id"],
            "body": json.dumps(
                {**record, "claim_id": f"EV{run_id}-{record['claim_id']}"}
            ),
        }
        for position, record in enumerate(
            sorted(records, key=lambda record: record["submitted_on"])
        )
    ]
    database.execute(insert(db.claims), copies)
    return [copy["claim_id"] for copy in copies]


def create(database: Connection, body: RunIn, used: Configuration) -> Run:
    """Create a run of one version with the claims it will work: the queue's,
    or for an evaluation copies of its set's."""
    values = {
        **body.model_dump(),
        **used.model_dump(include={"version", "model", "reasoning_effort"}),
        "status": "running",
        "stop_reason": None,
        "started_at": db.precise_now(),
    }
    run_id = database.execute(
        insert(db.runs)
        .values(**values, heard_at=values["started_at"])
        .returning(db.runs.c.run_id)
    ).scalar_one()
    claim_ids = (
        queue_to_work(database)
        if body.kind == "dispatch"
        else copy_claims(database, body, run_id)
    )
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


def read(database: Connection, run_id: int) -> Run | None:
    row = database.execute(select(db.runs).where(db.runs.c.run_id == run_id))
    found = row.mappings().first()
    return Run.model_validate(dict(found)) if found else None


def end(
    database: Connection, which: Any, status: RunStatus, reason: str | None = None
) -> int:
    """End the runs described that are still running. Return how many."""
    return database.execute(
        update(db.runs)
        .where(db.runs.c.status == "running", which)
        .values(status=status, stop_reason=reason, finished_at=db.precise_now())
    ).rowcount


def stop(database: Connection, run_id: int, reason: str) -> None:
    end(database, db.runs.c.run_id == run_id, "stopped", reason)


def stop_quiet(database: Connection, reason: str) -> None:
    """Stop the runs the agent has stopped speaking of. A round's evaluations are left
    to their round."""
    r = db.runs.c
    end(
        database,
        r.round_id.is_(None) & (r.heard_at < db.quiet_since()),
        "stopped",
        reason,
    )


def has_ended(run_id: int | None) -> HTTPException:
    return gone(f"Run {run_id} has ended")


def check_running(database: Connection, run_id: int) -> None:
    """Refuse a run's next claim once the run has ended."""
    r = db.runs.c
    status = database.execute(select(r.status).where(r.run_id == run_id)).scalar()
    if status != "running":
        raise has_ended(run_id)


def heard(database: Connection, run_id: int) -> None:
    """Note that the agent is still working a run, or tell it the run has ended."""
    r = db.runs.c
    noted = database.execute(
        update(db.runs)
        .where(r.run_id == run_id, r.status == "running")
        .values(heard_at=db.precise_now())
    ).rowcount
    if not noted:
        raise has_ended(run_id)


def record_call(database: Connection, claim_id: str, call: ModelCallIn) -> bool:
    """Save a model call, unless its run was stopped. The check is part of the
    insert, since on Supabase another statement is another round trip."""
    r = db.runs.c
    ended = exists().where(r.run_id == call.run_id, r.status == "stopped")
    values = {
        "claim_id": claim_id,
        "created_at": db.now(),
        **call.model_dump(exclude={"steps"}),
    }
    columns = db.model_calls.c
    row = [literal(value, columns[name].type) for name, value in values.items()]
    saved = database.execute(
        insert(db.model_calls)
        .from_select(list(values), select(*row).where(~ended))
        # The row itself, since on Postgres an insert has no count of its rows.
        .returning(db.model_calls.c.call_id)
    )
    return saved.first() is not None


def to_grade(database: Connection, run_id: int) -> list[Explanation]:
    """An evaluation's claims for the judge, or none for a dispatch."""
    check_running(database, run_id)
    c, d, h = db.claims, db.decisions, db.handler_decisions
    rows = database.execute(
        select(
            c.c.claim_id,
            d.c.decision,
            d.c.reason,
            d.c.section,
            h.c.decision.label("handler_decision"),
            h.c.reason.label("handler_reason"),
            h.c.reference,
        )
        .select_from(
            c.join(h, h.c.claim_id == c.c.copy_of).outerjoin(
                d, d.c.claim_id == c.c.claim_id
            )
        )
        .where(c.c.evaluation_id == run_id)
    )
    return [Explanation(**row) for row in rows.mappings()]


def finish(database: Connection, run_id: int, body: FinishIn, graded: Graded) -> None:
    """End a run, with its grades, or tell the agent it has already ended."""
    r = db.runs.c
    if not end(database, r.run_id == run_id, body.status, body.reason):
        raise has_ended(run_id)
    if graded.grades:
        database.execute(
            insert(db.grades),
            [{"claim_id": c, **dict(grade)} for c, grade in graded.grades.items()],
        )
        database.execute(
            update(db.runs).where(r.run_id == run_id).values(judge_cost=graded.cost)
        )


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
        sent_back=standing("sent_back"),
        left_for_handler=standing("needs_handler"),
        in_progress=standing("in_progress"),
        waiting=standing("waiting"),
    )


def payouts_over_limit(database: Connection) -> PayoutsOverLimit:
    """Count the queue's payments over the limit each claim was decided under, since a
    new limit applies to later decisions only."""
    c, d, p = db.claims.c, db.decisions.c, db.payments.c
    row = database.execute(
        select(func.count(), func.count(p.signed_off_by))
        .select_from(db.payments)
        .join(db.decisions, d.claim_id == p.claim_id)
        .join(db.claims, c.claim_id == p.claim_id)
        .where(c.evaluation_id.is_(None), p.amount > d.approval_limit)
    ).one()
    return PayoutsOverLimit(paid=row[0], signed_off=row[1])


def for_claim(table: Any) -> Any:
    """Join a table of a run's claims to the run's list of them."""
    listed = db.run_claims.c
    return (table.c.run_id == listed.run_id) & (table.c.claim_id == listed.claim_id)


def latest_dispatch(database: Connection) -> Dispatch | None:
    """Read the latest dispatch and its claims in one query, since the queue page
    asks for it every few seconds."""
    r, m, c, d = db.runs, db.run_claims, db.claims, db.decisions
    costs, times = (
        totals(db.model_calls, cost="cost", model_seconds="seconds"),
        totals(db.work_periods, seconds="seconds"),
    )
    latest = (
        select(func.max(r.c.run_id)).where(r.c.kind == "dispatch").scalar_subquery()
    )

    rows = (
        database.execute(
            select(
                *run_columns(),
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
    run = run_of(rows[0])
    return Dispatch(
        **run,
        claims=claims,
        summary=None if run["status"] == "running" else summarize(claims),
        cost=sum(claim.cost for claim in claims),
    )


def evaluation_rows(
    database: Connection, which: Any, *more: Any
) -> dict[int, list[RowMapping]]:
    """Read evaluations' claims beside the handlers' decisions, in one query, and
    group them by evaluation, newest first."""
    r, m, c, d = db.runs, db.run_claims, db.claims, db.decisions
    h, g = db.handler_decisions, db.grades
    costs, times = (
        totals(db.model_calls, cost="cost", model_seconds="seconds"),
        totals(db.work_periods, seconds="seconds"),
    )
    rows = database.execute(
        select(
            *run_columns(),
            d.c.decision,
            d.c.payout,
            h.c.decision.label("handler_decision"),
            h.c.payout.label("handler_payout"),
            g.c.score,
            func.coalesce(costs.c.cost, 0).label("cost"),
            func.coalesce(costs.c.model_seconds, 0).label("model_seconds"),
            func.coalesce(times.c.seconds, 0).label("seconds"),
            *more,
        )
        .select_from(
            r.join(m, m.c.run_id == r.c.run_id)
            .join(c, c.c.claim_id == m.c.claim_id)
            .join(h, h.c.claim_id == c.c.copy_of)
            .outerjoin(d, d.c.claim_id == m.c.claim_id)
            .outerjoin(g, g.c.claim_id == m.c.claim_id)
            .outerjoin(costs, for_claim(costs))
            .outerjoin(times, for_claim(times))
        )
        .where(r.c.kind == "evaluation", which)
        .order_by(r.c.run_id.desc(), m.c.position)
    ).mappings()
    grouped: dict[int, list[RowMapping]] = {}
    for row in rows:
        grouped.setdefault(row["run_run_id"], []).append(row)
    return grouped


@dataclass(frozen=True)
class Counted:
    """An evaluation that counts towards its version's scores."""

    version: int
    claim_set: ClaimSet
    averages: Averages


def of_a_round() -> Any:
    """The evaluations a version is judged by: whole sets, worked by a round to the
    end. One from the Scoreboard, a tiny one or one cut short doesn't count."""
    r = db.runs.c
    return r.round_id.is_not(None) & r.tiny.is_(False) & (r.status == "finished")


def counted(database: Connection, which: Any) -> list[Counted]:
    """The evaluations that count, newest first. One with no grade doesn't."""
    found = []
    for rows in evaluation_rows(database, of_a_round() & which).values():
        run, scores = run_of(rows[0]), scoring.score([scored(row) for row in rows])
        if scores.grade is not None:
            averages = Averages(runs=1, **scores.model_dump(exclude={"graded"}))
            found.append(Counted(run["version"], run["claim_set"], averages))
    return found


def latest_answers(database: Connection, version: int) -> list[RowMapping]:
    """The claims of a version's latest evaluation on the evaluation set, which the
    improver learns from, with the handlers' reasons."""
    r, c, d = db.runs.c, db.claims.c, db.decisions.c
    h, g = db.handler_decisions.c, db.grades.c
    found = evaluation_rows(
        database,
        of_a_round() & (r.version == version) & (r.claim_set == "evaluation"),
        *(c.copy_of, c.body, d.reason, d.section),
        *(h.reason.label("handler_reason"), h.reference),
        *(g.letter, g.same_grounds, g.same_section),
    )
    return next(iter(found.values()), [])


def right(row: RowMapping) -> bool:
    claim = scored(row)
    return scoring.is_right(claim.agent, claim.handler)


def scored(row: RowMapping) -> scoring.Scored:
    return scoring.Scored(
        agent=scoring.answer(row["decision"], row["payout"]),
        handler=scoring.Answer(row["handler_decision"], row["handler_payout"]),
        cost=row["cost"],
        seconds=row["seconds"],
        model_seconds=row["model_seconds"],
        grade=row["score"],
    )


def summary_of(rows: list[RowMapping]) -> EvaluationSummary:
    run = run_of(rows[0])
    ended = run["status"] != "running"
    return EvaluationSummary(
        **run,
        claim_count=len(rows),
        scores=scoring.score([scored(row) for row in rows]) if ended else None,
    )


def list_evaluations(database: Connection) -> list[EvaluationSummary]:
    every = evaluation_rows(database, db.runs.c.kind == "evaluation")
    return [summary_of(rows) for rows in every.values()]


def evaluation_claim(row: RowMapping) -> EvaluationClaim:
    """A copy with its score, unless the agent may still decide it."""
    settled = row["decision"] is not None or row["run_status"] != "running"
    claim = scored(row)
    return EvaluationClaim.model_validate(
        {
            **row,
            "summary": json.loads(row["body"])["summary"],
            "right": scoring.is_right(claim.agent, claim.handler) if settled else None,
            "mistake_cost": scoring.mistake_cost(claim.agent, claim.handler)
            if settled
            else None,
            "grade": None if row["score"] is None else dict(row),
        }
    )


def evaluation(database: Connection, run_id: int) -> Evaluation | None:
    c = db.claims.c
    g = db.grades.c
    more = (
        *(c.claim_id, c.copy_of, c.status, c.body, db.decisions.c.reason),
        *(g.letter, g.same_grounds, g.same_section),
    )
    rows = evaluation_rows(database, db.runs.c.run_id == run_id, *more).get(run_id)
    if rows is None:
        return None
    return Evaluation(
        **dict(summary_of(rows)), claims=[evaluation_claim(row) for row in rows]
    )
