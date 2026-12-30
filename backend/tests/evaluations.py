"""Whole evaluations written straight to the records, so that a test of a round doesn't
work 25 claims for each one."""

from sqlalchemy import insert, select, update

from backend import db
from backend.tests.decisions import MADE_BY, calculation
from backend.tests.test_runs import dispatch, finish


def work(run_id, wrong=0, cost=0.001, seconds=10.0):
    """Decide a run's claims as our handlers did, but for the first few."""
    c, h = db.claims.c, db.handler_decisions.c
    with db.session() as database:
        rows = database.execute(
            select(c.claim_id, h.decision, h.payout)
            .join(db.handler_decisions, h.claim_id == c.copy_of)
            .where(c.evaluation_id == run_id)
            .order_by(c.position)
        ).all()
        decided = []
        for i, (claim_id, decision, payout) in enumerate(rows):
            answer = (decision, payout)
            if i < wrong:
                answer = ("decline", 0) if decision == "approve" else ("approve", 100)
            decided.append(
                {
                    "claim_id": claim_id,
                    "decision": answer[0],
                    "payout": answer[1],
                    "reason": f"The agent's reason on {claim_id}.",
                    "section": "3. Trip Delay",
                    "calculation": calculation(answer[1])
                    if answer[0] == "approve"
                    else None,
                    "decided_by": MADE_BY,
                    "manual_version": "2026.2",
                    "approval_limit": 1000,
                    "decided_at": db.now(),
                }
            )
        ran = [{"claim_id": claim_id, "run_id": run_id} for claim_id, *_ in rows]
        database.execute(insert(db.decisions), decided)
        call = {"input_tokens": 100, "output_tokens": 10, "created_at": db.now()}
        database.execute(
            insert(db.model_calls),
            [{**each, **call, "cost": cost, "seconds": seconds} for each in ran],
        )
        database.execute(
            insert(db.work_periods),
            [{**each, "started_at": db.now(), "seconds": 2 * seconds} for each in ran],
        )
        database.execute(
            update(db.claims).where(c.evaluation_id == run_id).values(status="decided")
        )


def evaluate(client, claim_set, round_id=None, tiny=False, status="finished", **worked):
    """Run one evaluation from start to end, and return its id."""
    body = {"kind": "evaluation", "claim_set": claim_set, "tiny": tiny}
    created = dispatch(client, **body, round_id=round_id)
    assert created.status_code == 200, created.text
    run_id = created.json()["run_id"]
    if tiny and round_id:
        # The agent can't create one of these any more, but an earlier round may have.
        with db.session() as database:
            database.execute(
                update(db.runs).where(db.runs.c.run_id == run_id).values(tiny=True)
            )
    work(run_id, **worked)
    finish(client, run_id, status)
    return run_id
