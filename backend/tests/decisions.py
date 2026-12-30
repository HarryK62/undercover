"""Recording decisions in the tests. An approval needs a calculation of its payout, so
these put one on file first, whatever the payout a test wants."""

from sqlalchemy import update

from backend import db

MADE_BY = "UnderCover Agent, version 1"


def calculation(payout):
    return {"lines": [{"step": "What is covered", "amount": payout}], "payout": payout}


def calculated(claim_id, payout):
    """Put a calculation on a claim that has none, as `calculate_payout` would."""
    c = db.claims.c
    with db.session() as database:
        database.execute(
            update(db.claims)
            .where(c.claim_id == claim_id, c.calculation.is_(None))
            .values(calculation=calculation(round(payout, 2)))
        )


def body(decision, payout, **changes):
    return {
        "decision": decision,
        "payout": payout,
        "reason": "Covered.",
        "section": "3. Trip Delay",
        "decided_by": MADE_BY,
        **changes,
    }


def decide(client, claim_id, decision, payout, **changes):
    if decision == "approve":
        calculated(claim_id, payout)
    return client.post(
        f"/api/claims/{claim_id}/decision", json=body(decision, payout, **changes)
    )
