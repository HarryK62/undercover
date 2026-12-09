"""The UnderCover backend."""

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException

from backend import db
from backend.models import (
    Claim,
    ClaimHistory,
    ClaimSummary,
    Decision,
    Handler,
    Payment,
    Policy,
    Text,
)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.init()
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)

Db = Annotated[sqlite3.Connection, Depends(db.get_db)]


def not_found(what: str) -> HTTPException:
    return HTTPException(HTTPStatus.NOT_FOUND, f"{what} not found")


def load(database: sqlite3.Connection, table: str, key: str, value: str) -> Any:
    """Return the stored JSON body of one record, or None."""
    row = database.execute(
        f"SELECT body FROM {table} WHERE {key} = ?",  # noqa: S608
        (value,),
    ).fetchone()
    return json.loads(row["body"]) if row else None


def claim_row(database: sqlite3.Connection, claim_id: str) -> sqlite3.Row:
    row = database.execute(
        "SELECT * FROM claims WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    if not row:
        raise not_found(f"Claim {claim_id}")
    return row


def decision_of(database: sqlite3.Connection, claim_id: str) -> Decision | None:
    row = database.execute(
        "SELECT * FROM decisions WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    return Decision.model_validate(dict(row)) if row else None


def payment_of(database: sqlite3.Connection, claim_id: str) -> Payment | None:
    row = database.execute(
        "SELECT * FROM payments WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    return Payment.model_validate(dict(row)) if row else None


def document(database: sqlite3.Connection, name: str) -> str:
    row = database.execute(
        "SELECT body FROM documents WHERE name = ?", (name,)
    ).fetchone()
    return row["body"]


def build_claim(database: sqlite3.Connection, claim_id: str) -> Claim:
    row = claim_row(database, claim_id)
    return Claim(
        **json.loads(row["body"]),
        status=row["status"],
        decision=decision_of(database, claim_id),
        payment=payment_of(database, claim_id),
    )


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@app.get("/api/claims", operation_id="list_claims")
def list_claims(database: Db) -> list[ClaimSummary]:
    """List every claim in the queue, in queue order, with where it stands."""
    rows = database.execute(
        """
        SELECT c.body, c.status, cu.body AS customer, d.decision, d.payout
        FROM claims c
        JOIN customers cu ON cu.customer_id = json_extract(c.body, '$.customer_id')
        LEFT JOIN decisions d ON d.claim_id = c.claim_id
        ORDER BY c.position
        """
    ).fetchall()
    return [
        ClaimSummary(
            **json.loads(r["body"]),
            customer_name=json.loads(r["customer"])["name"],
            status=r["status"],
            decision=r["decision"],
            payout=r["payout"],
        )
        for r in rows
    ]


@app.get("/api/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, database: Db) -> Claim:
    """Get one claim in full, with its decision and payment if it has them."""
    return build_claim(database, claim_id)


@app.get("/api/policies/{policy_id}", operation_id="get_policy")
def get_policy(policy_id: str, database: Db) -> Policy:
    """Get one policy, with the limits of its plan."""
    policy = load(database, "policies", "policy_id", policy_id)
    if policy is None:
        raise not_found(f"Policy {policy_id}")
    plan = load(database, "plans", "plan", policy["plan"])
    return Policy(**policy, plan_details=plan)


@app.get("/api/customers/{customer_id}/history", operation_id="get_claim_history")
def get_claim_history(customer_id: str, database: Db) -> ClaimHistory:
    """Get a customer's earlier claims, without their contact details."""
    customer = load(database, "customers", "customer_id", customer_id)
    if customer is None:
        raise not_found(f"Customer {customer_id}")
    return ClaimHistory.model_validate(customer)


@app.get("/api/policy-wording", operation_id="get_policy_wording")
def get_policy_wording(database: Db) -> Text:
    """Get the policy wording, the contract that decisions follow."""
    return Text(text=document(database, "policy_wording"))


@app.get("/api/handlers", operation_id="list_handlers")
def list_handlers(database: Db) -> list[Handler]:
    """List the claims handlers who can sign off payouts."""
    rows = database.execute("SELECT body FROM handlers ORDER BY handler_id")
    return [Handler.model_validate_json(r["body"]) for r in rows]
