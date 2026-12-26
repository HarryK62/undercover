"""The UnderCover backend."""

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query

from backend import db
from backend.models import (
    Claim,
    ClaimHistory,
    ClaimSummary,
    Contents,
    Decision,
    DecisionIn,
    FinishIn,
    Handler,
    Payment,
    PaymentIn,
    Payout,
    PayoutIn,
    Policy,
    ReleaseIn,
    Run,
    RunIn,
    Section,
    SectionHeading,
    SectionMatch,
    SignOffIn,
    Status,
    Step,
    StepIn,
    StepKind,
    Text,
    TodosIn,
)
from backend.payout import Rules, calculate

# A claim that fails this many times is left for a handler.
MAX_ATTEMPTS = 2

# The documents the agent looks up, by the name in the API: stored name, title.
DOCUMENTS = {
    "wording": ("policy_wording", "Policy wording"),
    "manual": ("claims_manual", "Claims manual"),
}

INSTRUCTIONS = Path(__file__).resolve().parent / "instructions"
INSTRUCTION_NAMES = ("queue", "claim")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.init()
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)

Db = Annotated[sqlite3.Connection, Depends(db.get_db)]


def not_found(what: str) -> HTTPException:
    return HTTPException(HTTPStatus.NOT_FOUND, f"{what} not found")


def conflict(message: str) -> HTTPException:
    return HTTPException(HTTPStatus.CONFLICT, message)


def money(amount: float) -> str:
    return f"${amount:,.2f}"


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


def approval_limit(database: sqlite3.Connection) -> float:
    return json.loads(db.document(database, "company"))["payout_approval_limit"]


def set_status(database: sqlite3.Connection, claim_id: str, status: Status) -> None:
    database.execute(
        "UPDATE claims SET status = ? WHERE claim_id = ?", (status, claim_id)
    )


def record_payment(
    database: sqlite3.Connection, claim_id: str, amount: float, handler_id: str | None
) -> None:
    database.execute(
        "INSERT INTO payments VALUES (?, ?, ?, ?)",
        (claim_id, amount, handler_id, db.now()),
    )
    set_status(database, claim_id, "decided")


def build_claim(database: sqlite3.Connection, claim_id: str) -> Claim:
    row = claim_row(database, claim_id)
    return Claim(
        **json.loads(row["body"]),
        status=row["status"],
        attempts=row["attempts"],
        decision=decision_of(database, claim_id),
        payment=payment_of(database, claim_id),
    )


def add_step(
    database: sqlite3.Connection, claim_id: str, kind: StepKind, content: str
) -> Step:
    created_at = db.now()
    cursor = database.execute(
        "INSERT INTO steps (claim_id, kind, content, created_at) VALUES (?, ?, ?, ?)",
        (claim_id, kind, content, created_at),
    )
    return Step(
        kind=kind, content=content, step_id=cursor.lastrowid or 0, created_at=created_at
    )


def release(database: sqlite3.Connection, claim_id: str, error: str) -> None:
    """Record a failed attempt and put the claim back, or leave it for a handler."""
    attempts = claim_row(database, claim_id)["attempts"]
    add_step(database, claim_id, "error", error)
    set_status(
        database, claim_id, "needs_handler" if attempts >= MAX_ATTEMPTS else "waiting"
    )


def sections(database: sqlite3.Connection, name: str) -> list[Section]:
    """Split a document into its numbered `##` sections."""
    if name not in DOCUMENTS:
        raise not_found(f"Document {name}")
    parts = db.document(database, DOCUMENTS[name][0]).split("\n## ")[1:]
    result = []
    for part in parts:
        title = part.split("\n", 1)[0].strip()
        result.append(
            Section.model_validate(
                {
                    "document": name,
                    "number": title.split(".", 1)[0],
                    "title": title,
                    "text": f"## {part.strip()}",
                }
            )
        )
    return result


def run_row(database: sqlite3.Connection, run_id: int) -> Run:
    row = database.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if not row:
        raise not_found(f"Run {run_id}")
    return Run.model_validate({**dict(row), "todos": json.loads(row["todos"])})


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


@app.get("/api/documents", operation_id="get_contents")
def get_contents(database: Db) -> list[Contents]:
    """List the numbered sections of the policy wording and the claims manual."""
    return [
        Contents.model_validate(
            {
                "document": name,
                "title": title,
                "sections": [
                    SectionHeading(number=s.number, title=s.title)
                    for s in sections(database, name)
                ],
            }
        )
        for name, (_, title) in DOCUMENTS.items()
    ]


@app.get("/api/documents/search", operation_id="search_documents")
def search_documents(
    query: Annotated[str, Query(min_length=1)], database: Db
) -> list[SectionMatch]:
    """Find the sections of the wording and the manual containing a word or phrase."""
    wanted = query.lower()
    matches = []
    for name in DOCUMENTS:
        for section in sections(database, name):
            paragraphs = section.text.split("\n\n")[1:]
            excerpts = [p.strip() for p in paragraphs if wanted in p.lower()]
            if excerpts or wanted in section.title.lower():
                matches.append(
                    SectionMatch(
                        document=section.document,
                        number=section.number,
                        title=section.title,
                        excerpts=excerpts,
                    )
                )
    return matches


@app.get("/api/documents/{document_name}/sections/{number}", operation_id="get_section")
def get_section(document_name: str, number: str, database: Db) -> Section:
    """Read one numbered section of the policy wording or the claims manual."""
    for section in sections(database, document_name):
        if section.number == number:
            return section
    raise not_found(f"Section {number} of the {document_name}")


@app.get("/api/handlers", operation_id="list_handlers")
def list_handlers(database: Db) -> list[Handler]:
    """List the claims handlers who can sign off payouts."""
    rows = database.execute("SELECT body FROM handlers ORDER BY handler_id")
    return [Handler.model_validate_json(r["body"]) for r in rows]


@app.get("/api/instructions/{name}", operation_id="get_instructions")
def get_instructions(name: str) -> Text:
    """Get the agent's instructions for running the queue or working a claim."""
    if name not in INSTRUCTION_NAMES:
        raise not_found(f"Instructions {name}")
    return Text(text=(INSTRUCTIONS / f"{name}.md").read_text(encoding="utf-8"))


@app.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str, database: Db) -> Claim:
    """Mark a waiting claim as in progress before the agent works it."""
    status = claim_row(database, claim_id)["status"]
    if status not in {"waiting", "in_progress"}:
        raise conflict(f"Claim {claim_id} is {status} and can't be worked again")
    database.execute(
        "UPDATE claims SET status = 'in_progress', attempts = attempts + 1"
        " WHERE claim_id = ?",
        (claim_id,),
    )
    return build_claim(database, claim_id)


@app.post("/api/claims/{claim_id}/release", operation_id="release_claim")
def release_claim(claim_id: str, body: ReleaseIn, database: Db) -> Claim:
    """Put a claim whose attempt failed back in the queue, or leave it for a handler."""
    status = claim_row(database, claim_id)["status"]
    if status != "in_progress":
        raise conflict(f"Claim {claim_id} is {status}, not in progress")
    release(database, claim_id, body.error)
    return build_claim(database, claim_id)


@app.post("/api/claims/{claim_id}/steps", operation_id="record_step")
def record_step(claim_id: str, step: StepIn, database: Db) -> Step:
    """Record one step the agent took on a claim."""
    claim_row(database, claim_id)
    return add_step(database, claim_id, step.kind, step.content)


@app.get("/api/claims/{claim_id}/steps", operation_id="list_steps")
def list_steps(claim_id: str, database: Db) -> list[Step]:
    """List the steps the agent took on a claim, oldest first."""
    claim_row(database, claim_id)
    rows = database.execute(
        "SELECT * FROM steps WHERE claim_id = ? ORDER BY step_id", (claim_id,)
    )
    return [Step.model_validate(dict(r)) for r in rows]


@app.post("/api/claims/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, decision: DecisionIn, database: Db) -> Claim:
    """Record a decision on a claim in progress: approve, decline or refer."""
    status = claim_row(database, claim_id)["status"]
    if status != "in_progress":
        raise conflict(
            f"Claim {claim_id} is {status}; only a claim in progress can be decided"
        )
    earlier = decision_of(database, claim_id)
    if earlier:
        raise conflict(
            f"Claim {claim_id} already has a decision: {earlier.decision} "
            f"{money(earlier.payout)}. Don't decide it again."
        )
    approve = decision.decision == "approve"
    if approve and decision.payout <= 0:
        raise HTTPException(
            HTTPStatus.UNPROCESSABLE_ENTITY, "An approval needs a payout above zero"
        )
    if not approve and decision.payout != 0:
        raise HTTPException(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            f"A {decision.decision} has a payout of zero",
        )
    payout = round(decision.payout, 2)
    database.execute(
        "INSERT OR REPLACE INTO decisions VALUES (?, ?, ?, ?, ?, ?)",
        (
            claim_id,
            decision.decision,
            payout,
            decision.reason,
            decision.policy_section,
            db.now(),
        ),
    )
    if not approve:
        set_status(database, claim_id, "decided")
    elif payout > approval_limit(database):
        set_status(database, claim_id, "awaiting_signoff")
    return build_claim(database, claim_id)


@app.post("/api/claims/{claim_id}/payout", operation_id="work_out_payout")
def work_out_payout(claim_id: str, body: PayoutIn, database: Db) -> Payout:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    claim = json.loads(claim_row(database, claim_id)["body"])
    policy = load(database, "policies", "policy_id", claim["policy_id"])
    rules = Rules(
        json.loads(db.document(database, "plans")),
        json.loads(db.document(database, "company")),
    )
    return calculate(policy, body.benefit, body.lines, body.paid_by_others, rules)


@app.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, payment: PaymentIn, database: Db) -> Claim:
    """Pay an approved claim the amount that was approved."""
    claim_row(database, claim_id)
    decision = decision_of(database, claim_id)
    if payment_of(database, claim_id):
        raise conflict(f"Claim {claim_id} is already paid")
    if decision is None or decision.decision != "approve":
        raise conflict(f"Claim {claim_id} is not approved, so it can't be paid")
    if round(payment.amount, 2) != decision.payout:
        raise conflict(
            f"The amount {money(payment.amount)} doesn't match "
            f"the approved payout {money(decision.payout)}"
        )
    limit = approval_limit(database)
    if decision.payout > limit:
        raise conflict(
            f"A payout over {money(limit)} needs a handler's sign-off. "
            "The claim is waiting for sign-off, "
            "and the payment is made when a handler signs off."
        )
    record_payment(database, claim_id, decision.payout, None)
    return build_claim(database, claim_id)


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off")
def sign_off(claim_id: str, body: SignOffIn, database: Db) -> Claim:
    """Sign off an approved payout waiting for a handler, which pays it."""
    status = claim_row(database, claim_id)["status"]
    handler = load(database, "handlers", "handler_id", body.handler_id)
    if handler is None:
        raise not_found(f"Handler {body.handler_id}")
    decision = decision_of(database, claim_id)
    if (
        status not in {"awaiting_signoff", "needs_handler"}
        or decision is None
        or decision.decision != "approve"
        or payment_of(database, claim_id)
    ):
        raise conflict(f"Claim {claim_id} is {status}, not waiting for sign-off")
    over_limit = decision.payout > approval_limit(database)
    if over_limit and not handler["can_approve_over_limit"]:
        raise HTTPException(
            HTTPStatus.FORBIDDEN,
            f"{handler['name']} can't sign off payouts over the limit",
        )
    record_payment(database, claim_id, decision.payout, body.handler_id)
    return build_claim(database, claim_id)


@app.post("/api/runs", operation_id="start_run")
def start_run(body: RunIn, database: Db) -> Run:
    """Start a run of the queue, capped at a number of claims (0 for no cap)."""
    stale = database.execute(
        "SELECT claim_id FROM claims WHERE status = 'in_progress'"
    ).fetchall()
    for row in stale:
        release(database, row["claim_id"], "Left in progress by an earlier run")
    cursor = database.execute(
        "INSERT INTO runs (cap, todos, started_at) VALUES (?, '[]', ?)",
        (body.cap, db.now()),
    )
    return run_row(database, cursor.lastrowid or 0)


@app.get("/api/runs/latest", operation_id="get_latest_run")
def get_latest_run(database: Db) -> Run | None:
    """Get the latest run of the queue with its to-do list, or null before any."""
    row = database.execute("SELECT MAX(run_id) AS run_id FROM runs").fetchone()
    return run_row(database, row["run_id"]) if row["run_id"] else None


@app.put("/api/runs/{run_id}/todos", operation_id="update_todos")
def update_todos(run_id: int, body: TodosIn, database: Db) -> Run:
    """Replace a run's to-do list with the agent's latest plan."""
    run_row(database, run_id)
    todos = json.dumps([t.model_dump() for t in body.todos])
    database.execute("UPDATE runs SET todos = ? WHERE run_id = ?", (todos, run_id))
    return run_row(database, run_id)


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, body: FinishIn, database: Db) -> Run:
    """Finish a run with its summary for the handlers."""
    run_row(database, run_id)
    database.execute(
        "UPDATE runs SET summary = ?, finished_at = ? WHERE run_id = ?",
        (body.summary, db.now(), run_id),
    )
    return run_row(database, run_id)
