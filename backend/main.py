"""The UnderCover backend. A web server runs `app`, and AWS Lambda calls `handler`."""

import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, replace
from http import HTTPStatus
from typing import Any, Literal
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from mangum import Mangum
from sqlalchemy import Connection, RowMapping, Table, delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from backend import (
    agent_document,
    agent_service,
    copilot_routes,
    customers,
    db,
    judge,
    records,
    round_routes,
    rounds,
    routes,
    runs,
    settings,
    starting,
)
from backend.auth import AGENT, AGENT_OR_HANDLER, HANDLER, SignedIn
from backend.judge import Graded
from backend.models import (
    Amendable,
    Amendment,
    AmendmentConfirmation,
    AmendmentIn,
    Calculation,
    Claim,
    ClaimHistory,
    ClaimSummary,
    Confirmation,
    ConfirmedAmendmentIn,
    ConfirmedSettlementIn,
    Customer,
    Decision,
    DecisionIn,
    Dispatch,
    DispatchIn,
    Evaluation,
    EvaluationIn,
    EvaluationSummary,
    FinishIn,
    Handler,
    ModelCallIn,
    Payment,
    PaymentIn,
    Payout,
    PayoutChange,
    PayoutIn,
    PayoutsOverLimit,
    Policy,
    ReleaseIn,
    RoundRunIn,
    Run,
    RunIn,
    SendBackIn,
    SentBack,
    SettlementConfirmation,
    SettlementIn,
    SignOff,
    StartIn,
    Status,
    Step,
    StepIn,
    StepsIn,
    TakeIn,
    WorkPeriod,
)
from backend.pages import serve_pages
from backend.payout import Rules, amend, amendable_lines, calculate
from backend.records import Known, Records, known_records
from backend.requests import (
    Autocommit,
    Db,
    Read,
    conflict,
    in_turn,
    new_turns,
    not_found,
)

# A claim that fails this many times is left for a handler.
MAX_ATTEMPTS = 2
# Where an approval may stand for a handler to sign it off.
FOR_SIGN_OFF: set[Status] = {"awaiting_signoff", "needs_handler"}


@asynccontextmanager
async def lifespan(backend: FastAPI) -> AsyncIterator[None]:
    """Seed a new database, and get ready what a request on Lambda, where this doesn't
    run, makes when it first needs it."""
    db.init()
    backend.state.turns = new_turns()
    backend.state.records = records.load_new()
    yield


# The usual pages about the API would list every operation at a public address.
app = FastAPI(
    title="UnderCover",
    lifespan=lifespan,
    openapi_url=None,
    docs_url=None,
    redoc_url=None,
)
app.include_router(routes.router)
app.include_router(round_routes.router)
app.include_router(copilot_routes.router)
serve_pages(app)


def money(amount: float) -> str:
    return f"${amount:,.2f}"


def one(database: Connection, table: Table, claim_id: str) -> RowMapping | None:
    """Return a claim's row in a table keyed by claim, or None."""
    return (
        database.execute(select(table).where(table.c.claim_id == claim_id))
        .mappings()
        .first()
    )


def claim_row(database: Connection, claim_id: str) -> RowMapping:
    row = one(database, db.claims, claim_id)
    if not row:
        raise not_found(f"Claim {claim_id}")
    return row


def set_status(database: Connection, claim_id: str, status: Status) -> None:
    database.execute(
        update(db.claims).where(db.claims.c.claim_id == claim_id).values(status=status)
    )


@dataclass(frozen=True)
class Record:
    """A claim as stored, with its decision, payment and sign-off, and the approval
    limit it is held to: the one it was decided under, or today's."""

    row: dict[str, Any]
    decision: Decision | None
    payment: Payment | None
    sign_off: SignOff | None
    sent_back: list[SentBack]
    amendment: Amendment | None
    limit: float
    # The improver's round an evaluation's copy is part of, if any.
    round_id: int | None


def move(database: Connection, record: Record, status: Status, **changes: Any) -> None:
    """Move a claim on from the status it was read with, or refuse if another request
    has moved it since. Of two at the same moment, the database lets one through."""
    c, before = db.claims.c, record.row["status"]
    moved = database.execute(
        update(db.claims)
        .where(c.claim_id == record.row["claim_id"], c.status == before)
        .values(status=status, **changes)
    ).rowcount
    if not moved:
        claim_id = record.row["claim_id"]
        raise conflict(f"Claim {claim_id} isn't {before} any more. Look at it again.")


def record_payment(
    database: Connection, claim_id: str, amount: float, signed: SignOff | None
) -> Payment:
    """Pay a claim, recording who signed it off and when, from our own record."""
    payment = Payment(
        amount=amount,
        signed_off_by=signed and signed.handler_id,
        signed_off_at=signed and signed.signed_off_at,
        paid_at=db.now(),
    )
    database.execute(insert(db.payments).values(claim_id=claim_id, **dict(payment)))
    return payment


def joined(table: Table) -> list[Any]:
    """A table's columns, named after the table, for a claim's joined read."""
    return [column.label(f"{table.name}_{column.name}") for column in table.c]


def part[M: (Decision, Payment, SignOff)](
    row: RowMapping, table: Table, model: type[M]
) -> M | None:
    """Pick one joined table's record out of a claim's row, if there is one."""
    if row[f"{table.name}_claim_id"] is None:
        return None
    return model.model_validate(
        {column.name: row[f"{table.name}_{column.name}"] for column in table.c}
    )


def read_claim(database: Connection, claim_id: str) -> Record:
    """Read a claim with everything its reply needs in one query: on Supabase each
    query is a round trip. There is a row for each decision sent back."""
    c, d, p, s = db.claims, db.decisions, db.payments, db.sign_offs
    r, b, h = db.runs, db.sent_back, db.handlers
    a, by = db.amendments, db.handlers.alias("amender")
    limit = (
        select(db.settings.c.value)
        .where(db.settings.c.name == "approval_limit")
        .scalar_subquery()
    )
    rows = (
        database.execute(
            select(
                c,
                *joined(d),
                *joined(p),
                *joined(s),
                *joined(b),
                h.c.body.label("sent_by_body"),
                *joined(a),
                by.c.body.label("amended_by_body"),
                limit.label("limit"),
                r.c.round_id,
            )
            .select_from(
                c.outerjoin(d, d.c.claim_id == c.c.claim_id)
                .outerjoin(p, p.c.claim_id == c.c.claim_id)
                .outerjoin(s, s.c.claim_id == c.c.claim_id)
                .outerjoin(r, r.c.run_id == c.c.evaluation_id)
                .outerjoin(b, b.c.claim_id == c.c.claim_id)
                .outerjoin(h, h.c.handler_id == b.c.sent_by)
                .outerjoin(a, a.c.claim_id == c.c.claim_id)
                .outerjoin(by, by.c.handler_id == a.c.amended_by)
            )
            .where(c.c.claim_id == claim_id)
            .order_by(b.c.sent_back_id)
        )
        .mappings()
        .all()
    )
    if not rows:
        raise not_found(f"Claim {claim_id}")
    row = rows[0]
    decision = part(row, d, Decision)
    return Record(
        row={column.name: row[column.name] for column in c.c},
        decision=decision,
        payment=part(row, p, Payment),
        sign_off=part(row, s, SignOff),
        sent_back=[
            SentBack(
                sent_back_id=each["sent_back_sent_back_id"],
                decision=each["sent_back_decision"],
                note=each["sent_back_note"],
                sent_by=json.loads(each["sent_by_body"])["name"],
                sent_at=each["sent_back_sent_at"],
            )
            for each in rows
            if each["sent_back_sent_back_id"] is not None
        ],
        amendment=Amendment(
            decision=row["amendments_decision"],
            calculation=row["amendments_calculation"],
            amended_by=json.loads(row["amended_by_body"])["name"],
            amended_at=row["amendments_amended_at"],
        )
        if row["amendments_claim_id"] is not None
        else None,
        limit=decision.approval_limit if decision else row["limit"],
        round_id=row["round_id"],
    )


def calculation_to_amend(record: Record) -> Calculation | None:
    """The calculation a handler may still amend: that of an approval waiting for them,
    or the last one made before the agent referred the claim."""
    decision, status = record.decision, record.row["status"]
    if decision is None or record.payment or record.row["evaluation_id"] is not None:
        return None
    if decision.decision == "approve":
        return decision.calculation if status in FOR_SIGN_OFF else None
    if decision.decision != "refer":
        return None
    latest = record.row["calculation"]
    if latest is None and record.sent_back:
        latest = record.sent_back[-1].decision.calculation
    found = latest and Calculation.model_validate(latest)
    return found if found and found.payout > 0 else None


def claim_of(record: Record) -> Claim:
    decision, payment, signed = record.decision, record.payment, record.sign_off
    to_amend = calculation_to_amend(record)
    return Claim(
        **json.loads(record.row["body"]),
        status=record.row["status"],
        attempts=record.row["attempts"],
        thread_id=record.row["thread_id"],
        decision=decision,
        needs_sign_off=decision is not None
        and decision.decision == "approve"
        and payment is None
        and signed is None
        and decision.payout > record.limit,
        sign_off=signed,
        payment=payment,
        sent_back=record.sent_back,
        amendment=record.amendment,
        to_amend=to_amend
        and Amendable(lines=amendable_lines(to_amend), payout=to_amend.payout),
        evaluation_id=record.row["evaluation_id"],
    )


def build_claim(database: Connection, claim_id: str) -> Claim:
    return claim_of(read_claim(database, claim_id))


def with_status(record: Record, status: Status, **changes: Any) -> Record:
    """The record as a write leaves it, so the write can reply without reading
    the claim again."""
    return replace(record, row={**record.row, "status": status}, **changes)


def add_steps(database: Connection, claim_id: str, steps: list[StepIn]) -> list[Step]:
    """Record steps on a claim in one statement."""
    if not steps:
        return []
    created_at = db.now()
    step_ids = database.execute(
        insert(db.steps).returning(db.steps.c.step_id, sort_by_parameter_order=True),
        [
            {"claim_id": claim_id, "created_at": created_at, **step.model_dump()}
            for step in steps
        ],
    ).scalars()
    return [
        Step(**step.model_dump(), step_id=step_id, created_at=created_at)
        for step, step_id in zip(steps, step_ids, strict=True)
    ]


@contextmanager
def known(what: str) -> Iterator[None]:
    """Refuse a write that names a claim or a run we don't have. The database
    checks it, which saves a round trip to look first."""
    try:
        yield
    except IntegrityError as error:
        raise not_found(what) from error


def release(database: Connection, claim_id: str, error: str) -> None:
    """Record a failed attempt and put the claim back, or leave it for a handler."""
    attempts = claim_row(database, claim_id)["attempts"]
    add_steps(database, claim_id, [StepIn(kind="error", content=error, sources=[])])
    set_status(
        database, claim_id, "needs_handler" if attempts >= MAX_ATTEMPTS else "waiting"
    )
    # The next attempt starts afresh, on a thread of its own.
    database.execute(
        update(db.claims).where(db.claims.c.claim_id == claim_id).values(thread_id=None)
    )


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@app.get(
    "/api/agent/openapi.json",
    operation_id="get_agent_document",
    dependencies=AGENT_OR_HANDLER,
)
def get_agent_document(request: Request) -> dict[str, Any]:
    """Get the API document of the claim agent's own operations, for a Gateway."""
    return agent_document.agent_document(request.app.routes)


@app.get("/api/claims", operation_id="list_claims", dependencies=HANDLER)
def list_claims(database: Read) -> list[ClaimSummary]:
    """List every claim in the queue, in queue order, with where it stands."""
    return customers.queue(database)


@app.get(
    "/api/claims/{claim_id}", operation_id="get_claim", dependencies=AGENT_OR_HANDLER
)
def get_claim(claim_id: str, database: Read) -> Claim:
    """Get one claim in full, with its decision and payment if it has them."""
    return build_claim(database, claim_id)


@app.get(
    "/api/policies/{policy_id}",
    operation_id="get_policy",
    dependencies=AGENT_OR_HANDLER,
)
def get_policy(policy_id: str, known: Known) -> Policy:
    """Get one policy, with the limits of its plan."""
    policy = known.policies.get(policy_id)
    if policy is None:
        raise not_found(f"Policy {policy_id}")
    return Policy.model_validate(
        {**policy, "plan_details": known.plans[policy["plan"]]}
    )


@app.get(
    "/api/customers/{customer_id}/history",
    operation_id="get_claim_history",
    dependencies=AGENT_OR_HANDLER,
)
def get_claim_history(customer_id: str, known: Known) -> ClaimHistory:
    """Get a customer's earlier claims, without their contact details."""
    customer = known.customers.get(customer_id)
    if customer is None:
        raise not_found(f"Customer {customer_id}")
    return ClaimHistory.model_validate(customer)


@app.get("/api/customers", operation_id="find_customers", dependencies=HANDLER)
def find_customers(
    name: customers.Name, database: Read, known: Known
) -> list[Customer]:
    """Find customers by part of their name, with their policies and claims."""
    return customers.find(database, known, name)


@app.get(
    "/api/customers/{customer_id}", operation_id="get_customer", dependencies=HANDLER
)
def get_customer(customer_id: str, database: Read, known: Known) -> Customer:
    """Get one customer, with their policies and claims."""
    if customer_id not in known.customers:
        raise not_found(f"Customer {customer_id}")
    return customers.with_claims(database, known, [customer_id])[0]


@app.get("/api/handlers", operation_id="list_handlers", dependencies=HANDLER)
def list_handlers(known: Known) -> list[Handler]:
    """List the claims handlers who can sign off payouts."""
    return [Handler.model_validate(handler) for handler in known.handlers.values()]


@app.get("/api/me", operation_id="get_me")
def get_me(handler: SignedIn) -> Handler:
    """Get the handler who is signed in, and whether they can approve over the limit."""
    return handler


@app.post(
    "/api/claims/{claim_id}/start", operation_id="start_claim", dependencies=AGENT
)
def start_claim(claim_id: str, body: StartIn, database: Db) -> Claim:
    """Count a new attempt at a claim, on a new thread, before the agent works it."""
    if body.run_id is not None:
        runs.check_running(database, body.run_id)
    record = read_claim(database, claim_id)
    status = record.row["status"]
    if status != "waiting":
        raise conflict(f"Claim {claim_id} is {status}, not waiting to be worked")
    if record.round_id is not None:
        rounds.check_claim(database, record.round_id)
    attempt = record.row["attempts"] + 1
    # Random, so a thread id is never used twice, even after a reseed.
    thread_id = f"{claim_id}-{attempt}-{uuid4().hex[:6]}"
    started = {
        "attempts": attempt,
        "thread_id": thread_id,
        "calculation": None,
        "heard_at": None,
    }
    move(database, record, "in_progress", **started)
    row = {**record.row, **started, "status": "in_progress"}
    return claim_of(replace(record, row=row))


@app.post("/api/claims/{claim_id}/take", operation_id="take_claim", dependencies=AGENT)
def take_claim(claim_id: str, body: TakeIn, database: Db) -> Claim:
    """Take a claim sent back, or for a dispatch one left in progress, to work it."""
    if body.run_id is not None:
        runs.check_running(database, body.run_id)
    record = read_claim(database, claim_id)
    status, heard_at = record.row["status"], record.row["heard_at"]
    if status not in ({"sent_back"} if body.resuming else {"sent_back", "in_progress"}):
        raise conflict(f"Claim {claim_id} is {status}, so it can't be taken")
    if status == "in_progress" and heard_at and heard_at >= db.quiet_since():
        raise conflict(f"Claim {claim_id} is being worked after a handler's answer")
    heard = db.precise_now() if body.resuming else None
    move(database, record, "in_progress", heard_at=heard)
    return claim_of(with_status(record, "in_progress"))


@app.post(
    "/api/claims/{claim_id}/heard", operation_id="claim_heard", dependencies=AGENT
)
def claim_heard(claim_id: str, database: Autocommit) -> None:
    """Note that the agent is still working a claim a handler sent back."""
    c = db.claims.c
    database.execute(
        update(db.claims)
        .where(c.claim_id == claim_id, c.status == "in_progress")
        .values(heard_at=db.precise_now())
    )


@app.post(
    "/api/claims/{claim_id}/release", operation_id="release_claim", dependencies=AGENT
)
def release_claim(claim_id: str, body: ReleaseIn, database: Db) -> Claim:
    """Put a claim whose attempt failed back in the queue, or leave it for a handler."""
    status = claim_row(database, claim_id)["status"]
    if status != "in_progress":
        raise conflict(f"Claim {claim_id} is {status}, not in progress")
    release(database, claim_id, body.error)
    return build_claim(database, claim_id)


@app.post(
    "/api/claims/{claim_id}/steps", operation_id="record_steps", dependencies=AGENT
)
def record_steps(claim_id: str, body: StepsIn, database: Autocommit) -> list[Step]:
    """Record steps the agent took on a claim, in order."""
    with known(f"Claim {claim_id}"):
        return add_steps(database, claim_id, body.steps)


@app.post(
    "/api/claims/{claim_id}/model-calls",
    operation_id="record_model_call",
    dependencies=AGENT,
)
def record_model_call(
    claim_id: str, body: ModelCallIn, database: Autocommit
) -> list[Step]:
    """Record a model call's tokens and cost, with the steps it led to."""
    # A crash between the two would only lose steps from the claim's page.
    with known(f"Claim {claim_id} or run {body.run_id}"):
        if not runs.record_call(database, claim_id, body):
            raise runs.has_ended(body.run_id)
        return add_steps(database, claim_id, body.steps)


@app.post("/api/claims/{claim_id}/work", operation_id="record_work", dependencies=AGENT)
def record_work(claim_id: str, period: WorkPeriod, database: Autocommit) -> WorkPeriod:
    """Record a stretch of the agent's work on a claim, once it has ended."""
    with known(f"Claim {claim_id} or run {period.run_id}"):
        database.execute(
            insert(db.work_periods).values(claim_id=claim_id, **period.model_dump())
        )
    return period


@app.get(
    "/api/claims/{claim_id}/steps", operation_id="list_steps", dependencies=HANDLER
)
def list_steps(claim_id: str, database: Read) -> list[Step]:
    """List the steps the agent took on a claim, oldest first."""
    claim_row(database, claim_id)
    rows = database.execute(
        select(db.steps)
        .where(db.steps.c.claim_id == claim_id)
        .order_by(db.steps.c.step_id)
    ).mappings()
    return [Step.model_validate(dict(r)) for r in rows]


def incomplete(*missing: str) -> HTTPException:
    """Refuse a decision record that falls short, saying what it needs."""
    return HTTPException(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "The decision record falls short of claims manual section 14. It needs "
        f"{' and '.join(missing)}.",
    )


def check_request(decision: DecisionIn) -> None:
    """Refuse a decision that is incomplete whatever the claim."""
    said = {
        "a reason in plain language": decision.reason,
        "the section relied on": decision.section,
        "who or what made the decision": decision.decided_by,
    }
    missing = [what for what, text in said.items() if not text.strip()]
    approve = decision.decision == "approve"
    if approve and decision.payout <= 0:
        missing.append("a payout above zero, as it is an approval")
    if not approve and decision.payout != 0:
        missing.append(f"a payout of zero, as it is a {decision.decision}")
    if missing:
        raise incomplete(*missing)


def calculation_for(payout: float, record: Record) -> Calculation:
    """The calculation an approval rests on, or refuse one without its own."""
    if record.row["calculation"] is None:
        raise incomplete(
            "a calculation from this attempt, so work out the payout with "
            "calculate_payout first"
        )
    calculation = Calculation.model_validate(record.row["calculation"])
    if payout != calculation.payout:
        raise incomplete(
            f"the payout of its calculation, {money(calculation.payout)}, not "
            f"{money(payout)}. Record that payout, or calculate it again"
        )
    return calculation


@app.post(
    "/api/claims/{claim_id}/decision",
    operation_id="record_decision",
    dependencies=AGENT,
)
def record_decision(
    claim_id: str, decision: DecisionIn, database: Db, known: Known
) -> Claim:
    """Record a decision on a claim in progress: approve, decline or refer."""
    check_request(decision)
    payout = round(decision.payout, 2)
    record = read_claim(database, claim_id)
    status, earlier = record.row["status"], record.decision
    # After a restart the agent may send a decision again: that one is done.
    if earlier and (earlier.decision, earlier.payout) == (
        decision.decision,
        payout,
    ):
        return claim_of(record)
    if earlier:
        raise conflict(
            f"Claim {claim_id} already has a decision: {earlier.decision} "
            f"{money(earlier.payout)}. Don't decide it again."
        )
    if status != "in_progress":
        raise conflict(
            f"Claim {claim_id} is {status}; only a claim in progress can be decided"
        )
    approve = decision.decision == "approve"
    made = Decision(
        **{**decision.model_dump(), "payout": payout},
        calculation=calculation_for(payout, record) if approve else None,
        manual_version=known.versions["claims_manual"],
        approval_limit=record.limit,
        decided_at=db.now(),
    )
    database.execute(
        insert(db.decisions).values(claim_id=claim_id, **made.model_dump())
    )
    if not approve:
        status = "decided"
    elif made.payout > record.limit:
        status = "awaiting_signoff"
    if status != "in_progress":
        move(database, record, status)
    return claim_of(with_status(record, status, decision=made))


def worked_out(record: Record, body: PayoutIn, known: Records) -> Payout:
    """What a claim pays for what is covered, by our payout rules."""
    policy = known.policies[json.loads(record.row["body"])["policy_id"]]
    rules = Rules(
        json.loads(known.documents["plans"]),
        json.loads(known.documents["company"]),
        record.limit,
    )
    return calculate(policy, body.benefit, body.lines, body.paid_by_others, rules)


@app.post(
    "/api/claims/{claim_id}/payout", operation_id="calculate_payout", dependencies=AGENT
)
def calculate_payout(
    claim_id: str, body: PayoutIn, database: Autocommit, known: Known
) -> Payout:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    # The calculation is kept, as an approval must record its payout.
    worked = worked_out(read_claim(database, claim_id), body, known)
    kept = Calculation(lines=worked.calculation, payout=worked.payout)
    database.execute(
        update(db.claims)
        .where(db.claims.c.claim_id == claim_id)
        .values(calculation=kept.model_dump())
    )
    return worked


@app.post(
    "/api/claims/{claim_id}/payment", operation_id="pay_claim", dependencies=AGENT
)
def pay_claim(claim_id: str, payment: PaymentIn, database: Db) -> Claim:
    """Pay an approved claim the amount that was approved."""
    # Before the claim is read, so an amount over the limit gets the same answer on any
    # claim. A handler's sign-off pays those.
    limit = settings.approval_limit(database)
    if payment.amount > limit:
        raise HTTPException(
            HTTPStatus.FORBIDDEN,
            f"{money(payment.amount)} is over the approval limit of {money(limit)}. "
            "Only a handler's sign-off can pay it.",
        )
    record = read_claim(database, claim_id)
    decision, paid = record.decision, record.payment
    # After a restart the agent may pay again: the payment already made is done.
    if paid and paid.amount == round(payment.amount, 2):
        return claim_of(record)
    if paid:
        raise conflict(f"Claim {claim_id} is already paid {money(paid.amount)}")
    if decision is None or decision.decision != "approve":
        raise conflict(f"Claim {claim_id} is not approved, so it can't be paid")
    if round(payment.amount, 2) != decision.payout:
        raise conflict(
            f"The amount {money(payment.amount)} doesn't match "
            f"the approved payout {money(decision.payout)}"
        )
    # Decided under a lower limit than today's.
    if decision.payout > record.limit:
        raise conflict(
            f"A payout over {money(record.limit)} needs a handler's sign-off. "
            "The claim is waiting for sign-off, "
            "and the payment is made when a handler signs off."
        )
    move(database, record, "decided")
    made = record_payment(database, claim_id, decision.payout, None)
    return claim_of(with_status(record, "decided", payment=made))


@app.post("/api/claims/{claim_id}/hold", operation_id="hold_claim", dependencies=AGENT)
def hold_claim(claim_id: str, database: Db) -> Claim:
    """Have an approved claim whose payment the Gateway refused wait for a sign-off."""
    record = read_claim(database, claim_id)
    status, decision = record.row["status"], record.decision
    approved = decision is not None and decision.decision == "approve"
    # After a restart the agent may ask again: a claim already waiting is done.
    if (
        not approved
        or record.payment
        or status not in {"in_progress", "awaiting_signoff"}
    ):
        raise conflict(
            f"Claim {claim_id} is {status}; only an approved, unpaid claim in progress "
            "can wait for a sign-off"
        )
    move(database, record, "awaiting_signoff")
    return claim_of(with_status(record, "awaiting_signoff"))


def decision_to(
    act: Literal["sign off", "send back"],
    record: Record,
    handler: Handler,
    among: set[Status],
) -> Decision:
    """The approval a handler may act on, or a refusal that says why they can't."""
    claim_id, status = record.row["claim_id"], record.row["status"]
    decision = record.decision
    verb, _, way = act.partition(" ")
    if record.row["evaluation_id"] is not None:
        raise conflict(
            f"Claim {claim_id} is a copy made for an evaluation, "
            f"so nobody can {verb} it {way}"
        )
    if (
        status not in among
        or decision is None
        or decision.decision != "approve"
        or record.payment
        or record.sign_off
    ):
        raise conflict(f"Claim {claim_id} is {status}, not waiting for sign-off")
    if decision.payout > record.limit and not handler.can_approve_over_limit:
        raise HTTPException(
            HTTPStatus.FORBIDDEN,
            f"{handler.name} can't {act} payouts over the limit",
        )
    return decision


def signed_off(database: Connection, claim_id: str, handler: Handler) -> Claim:
    """Record a sign-off and pay the claim, while it waits for a handler."""
    record = read_claim(database, claim_id)
    decision = decision_to("sign off", record, handler, FOR_SIGN_OFF)
    move(database, record, "decided")
    signed = SignOff(handler_id=handler.handler_id, signed_off_at=db.now())
    database.execute(insert(db.sign_offs).values(claim_id=claim_id, **dict(signed)))
    paid = record_payment(database, claim_id, decision.payout, signed)
    return claim_of(with_status(record, "decided", sign_off=signed, payment=paid))


@app.get("/api/claims/{claim_id}/sign-off", operation_id="check_sign_off")
def check_sign_off(
    claim_id: str, handler: SignedIn, database: Read, known: Known
) -> Confirmation:
    """Get what signing a claim off would pay, or why the handler can't sign it off."""
    record = read_claim(database, claim_id)
    decision = decision_to("sign off", record, handler, FOR_SIGN_OFF)
    return Confirmation(
        claim_id=claim_id,
        customer_name=known.customers[record.row["customer_id"]]["name"],
        amount=decision.payout,
        reason=decision.reason,
    )


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off")
async def sign_off(
    claim_id: str, handler: SignedIn, request: Request, tasks: BackgroundTasks
) -> Claim:
    """Sign off an approved payout waiting for a handler, which pays it."""
    # In a transaction of its own, so the agent hears of the sign-off once it is saved
    # and the request holds no connection while it asks.
    claim = await in_turn(request, lambda db: signed_off(db, claim_id, handler))
    tasks.add_task(agent_service.resume_claim, claim_id)
    return claim


def sent_back(
    database: Connection, claim_id: str, handler: Handler, note: str
) -> Claim:
    """Keep the decision with the handler's note and clear it, while the claim waits
    for a sign-off. A new approval then needs a new calculation."""
    record = read_claim(database, claim_id)
    decision = decision_to("send back", record, handler, {"awaiting_signoff"})
    move(database, record, "sent_back", calculation=None, heard_at=None)
    kept = {"decision": decision.model_dump(), "note": note, "sent_at": db.now()}
    b = db.sent_back
    sent_back_id = database.execute(
        insert(b)
        .values(claim_id=claim_id, sent_by=handler.handler_id, **kept)
        .returning(b.c.sent_back_id)
    ).scalar_one()
    d = db.decisions
    database.execute(delete(d).where(d.c.claim_id == claim_id))
    step = StepIn(kind="sent_back", content=f"{handler.name}: {note}", sources=[])
    add_steps(database, claim_id, [step])
    latest = SentBack(
        sent_back_id=sent_back_id,
        decision=decision,
        note=note,
        sent_by=handler.name,
        sent_at=kept["sent_at"],
    )
    every = [*record.sent_back, latest]
    return claim_of(with_status(record, "sent_back", decision=None, sent_back=every))


@app.post("/api/claims/{claim_id}/send-back", operation_id="send_back_claim")
async def send_back_claim(
    claim_id: str,
    body: SendBackIn,
    handler: SignedIn,
    request: Request,
    tasks: BackgroundTasks,
) -> Claim:
    """Send an approval waiting for sign-off back to the agent, with a note."""
    claim = await in_turn(
        request, lambda db: sent_back(db, claim_id, handler, body.note)
    )
    tasks.add_task(agent_service.resume_claim, claim_id)
    return claim


def unusable(why: str) -> HTTPException:
    return HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, why)


@dataclass(frozen=True)
class Amended:
    """A payout as a handler would have it, and the calculation it comes from."""

    before: Calculation
    after: Calculation
    changes: list[PayoutChange]


def amended(record: Record, handler: Handler, asked: AmendmentIn) -> Amended:
    """Work out what an amendment pays, or refuse it and say why."""
    claim_id = record.row["claim_id"]
    if not handler.can_approve_over_limit:
        raise HTTPException(HTTPStatus.FORBIDDEN, f"{handler.name} can't amend payouts")
    before, decision = calculation_to_amend(record), record.decision
    if before is None or decision is None:
        raise conflict(f"Claim {claim_id} has no unpaid calculation to amend")
    lines = {entry.line: entry for entry in amendable_lines(before)}
    amounts = {change.line: round(change.amount, 2) for change in asked.changes}
    if len(amounts) < len(asked.changes):
        raise unusable("Change each line once")
    for number, amount in amounts.items():
        if number not in lines:
            raise unusable(f"The calculation has no line {number}")
        if amount > lines[number].amount:
            raise unusable(
                f"An amendment can only lower a line. Line {number} is "
                f"{money(lines[number].amount)}"
            )
    changes = [
        PayoutChange(step=lines[number].step, was=lines[number].amount, now=amount)
        for number, amount in sorted(amounts.items())
        if amount != lines[number].amount
    ]
    # A referral may stand as it was worked out, once a handler has settled it.
    if not changes and decision.decision == "approve":
        raise unusable("This changes nothing. Sign the claim off instead")
    after = amend(before, amounts)
    if after.payout <= 0:
        raise unusable("Nothing would be left to pay")
    return Amended(before, after, changes)


@app.post("/api/claims/{claim_id}/amendment/check", operation_id="check_amendment")
def check_amendment(
    claim_id: str, body: AmendmentIn, handler: SignedIn, database: Read, known: Known
) -> AmendmentConfirmation:
    """Get what an amended payout would pay, or why the handler can't amend it."""
    record = read_claim(database, claim_id)
    worked = amended(record, handler, body)
    return AmendmentConfirmation(
        claim_id=claim_id,
        customer_name=known.customers[record.row["customer_id"]]["name"],
        amount=worked.after.payout,
        reason=body.reason,
        was=worked.before.payout,
        changes=worked.changes,
    )


def confirmed(claim_id: str, told: float, pays: float) -> None:
    """Refuse a payment that isn't the one the handler was shown."""
    if round(told, 2) != pays:
        raise conflict(
            f"Claim {claim_id} would now pay {money(pays)}, not {money(told)}. "
            "Look at it again."
        )


def decided_by(
    handler: Handler, record: Record, manual_version: str, **made: Any
) -> Decision:
    return Decision(
        decided_by=f"{handler.name}, {handler.role}",
        manual_version=manual_version,
        approval_limit=record.limit,
        decided_at=db.now(),
        **made,
    )


def overruled(
    database: Connection, record: Record, handler: Handler, made: Decision, said: str
) -> Claim:
    """Put the handler's decision in place of the agent's, which is kept, and pay it if
    it is an approval."""
    claim_id, original = record.row["claim_id"], record.decision
    before = calculation_to_amend(record)
    assert original is not None  # noqa: S101
    move(database, record, "decided")
    kept = {
        "decision": original.model_dump(),
        # Without one, this is saved as a JSON null, which the column takes.
        "calculation": before and before.model_dump(),
        "amended_at": made.decided_at,
    }
    # A referral is decided before and after, so of two at once this lets one through.
    try:
        database.execute(
            insert(db.amendments).values(
                claim_id=claim_id, amended_by=handler.handler_id, **kept
            )
        )
    except IntegrityError as error:
        raise conflict(f"A handler has already decided claim {claim_id}") from error
    database.execute(
        update(db.decisions)
        .where(db.decisions.c.claim_id == claim_id)
        .values(**made.model_dump())
    )
    signed = paid = None
    if made.decision == "approve":
        signed = SignOff(handler_id=handler.handler_id, signed_off_at=made.decided_at)
        database.execute(insert(db.sign_offs).values(claim_id=claim_id, **dict(signed)))
        paid = record_payment(database, claim_id, made.payout, signed)
    add_steps(database, claim_id, [StepIn(kind="amended", content=said, sources=[])])
    return claim_of(
        with_status(
            record,
            "decided",
            decision=made,
            sign_off=signed,
            payment=paid,
            amendment=Amendment(amended_by=handler.name, **kept),
        )
    )


def approved_amended(
    database: Connection,
    record: Record,
    handler: Handler,
    asked: ConfirmedAmendmentIn,
    manual_version: str,
) -> Claim:
    """Approve and pay what an amendment leaves."""
    worked = amended(record, handler, asked)
    payout, original = worked.after.payout, record.decision
    assert original is not None  # noqa: S101
    confirmed(record.row["claim_id"], asked.payout, payout)
    made = decided_by(
        handler,
        record,
        manual_version,
        decision="approve",
        payout=payout,
        reason=asked.reason,
        section=original.section,
        calculation=worked.after,
    )
    said = (
        f"{handler.name} approved {money(payout)}, from a calculation of "
        f"{money(worked.before.payout)}: {asked.reason}"
    )
    return overruled(database, record, handler, made, said)


@app.post("/api/claims/{claim_id}/amendment", operation_id="amend_claim")
async def amend_claim(
    claim_id: str,
    body: ConfirmedAmendmentIn,
    handler: SignedIn,
    request: Request,
    tasks: BackgroundTasks,
) -> Claim:
    """Approve a payout with some of its lines lowered or left out, which pays it."""
    known = await known_records(request)
    version = known.versions["claims_manual"]

    def work(database: Connection) -> tuple[Claim, bool]:
        record = read_claim(database, claim_id)
        claim = approved_amended(database, record, handler, body, version)
        return claim, record.row["status"] in FOR_SIGN_OFF

    claim, waited = await in_turn(request, work)
    # The agent's work on a referral has ended, so it has nothing to carry on with.
    if waited:
        tasks.add_task(agent_service.resume_claim, claim_id)
    return claim


def settlement(
    record: Record, handler: Handler, asked: SettlementIn, known: Records
) -> Calculation | None:
    """Work out what a handler's decision on a referred claim pays, or refuse it and
    say why. A decline has no calculation."""
    claim_id, decision = record.row["claim_id"], record.decision
    if record.row["evaluation_id"] is not None:
        raise conflict(
            f"Claim {claim_id} is a copy made for an evaluation, so nobody decides it"
        )
    if decision is None or decision.decision != "refer":
        raise conflict(f"Claim {claim_id} isn't referred to a handler")
    if asked.decision == "decline":
        if asked.covered is not None:
            raise unusable("A decline covers nothing")
        return None
    if asked.covered is None:
        raise unusable("An approval needs what is covered")
    claimed = json.loads(record.row["body"])["amount_claimed"]
    covered = round(sum(line.amount for line in asked.covered.lines), 2)
    if covered > claimed:
        raise unusable(
            f"That covers {money(covered)}, more than the {money(claimed)} claimed"
        )
    worked = worked_out(record, asked.covered, known)
    if worked.payout <= 0:
        raise unusable("Nothing would be left to pay. Decline the claim instead")
    if worked.needs_sign_off and not handler.can_approve_over_limit:
        raise HTTPException(
            HTTPStatus.FORBIDDEN,
            f"This would pay {money(worked.payout)}. {handler.name} can't approve "
            f"payouts over the limit of {money(record.limit)}",
        )
    return Calculation(lines=worked.calculation, payout=worked.payout)


@app.post("/api/claims/{claim_id}/settlement/check", operation_id="check_settlement")
def check_settlement(
    claim_id: str, body: SettlementIn, handler: SignedIn, database: Read, known: Known
) -> SettlementConfirmation:
    """Get what a decision on a referred claim would pay, or why it can't be made."""
    record = read_claim(database, claim_id)
    calculation = settlement(record, handler, body, known)
    return SettlementConfirmation(
        claim_id=claim_id,
        customer_name=known.customers[record.row["customer_id"]]["name"],
        amount=calculation.payout if calculation else 0,
        reason=body.reason,
        decision=body.decision,
        section=body.section,
        calculation=calculation,
    )


@app.post("/api/claims/{claim_id}/settlement", operation_id="settle_claim")
def settle_claim(
    claim_id: str,
    body: ConfirmedSettlementIn,
    handler: SignedIn,
    database: Db,
    known: Known,
) -> Claim:
    """Approve a claim the agent referred, which pays it, or decline it."""
    record = read_claim(database, claim_id)
    calculation = settlement(record, handler, body, known)
    payout = calculation.payout if calculation else 0
    confirmed(claim_id, body.payout, payout)
    made = decided_by(
        handler,
        record,
        known.versions["claims_manual"],
        decision=body.decision,
        payout=payout,
        reason=body.reason,
        section=body.section,
        calculation=calculation,
    )
    did = f"approved {money(payout)}" if calculation else "declined the claim"
    said = f"{handler.name} {did}: {body.reason}"
    # The agent's work on a referral has ended, so there is nobody to tell.
    return overruled(database, record, handler, made, said)


@app.get(
    "/api/payouts-over-limit",
    operation_id="get_payouts_over_limit",
    dependencies=HANDLER,
)
def get_payouts_over_limit(database: Read) -> PayoutsOverLimit:
    """Count the queue's payouts over the approval limit, and those signed off."""
    return runs.payouts_over_limit(database)


@app.post("/api/runs", operation_id="create_run", dependencies=AGENT)
def create_run(body: RoundRunIn, database: Db, known: Known) -> Run:
    """Create one of a round's evaluations, with copies of the claims it will work."""
    # This also holds the round, so a handler can't stop it before the run is saved.
    rounds.heard(database, body.round_id)
    used = rounds.config_for(database, known, body.round_id, body.claim_set)
    run = RunIn(kind="evaluation", tiny=False, **body.model_dump())
    return runs.create(database, run, used)


@app.get("/api/runs/{run_id}", operation_id="get_run", dependencies=AGENT_OR_HANDLER)
def get_run(run_id: int, database: Read) -> Run:
    """Get a run, with whether it is still going."""
    found = runs.read(database, run_id)
    if found is None:
        raise not_found(f"Run {run_id}")
    return found


@app.get(
    "/api/runs/{run_id}/claims", operation_id="list_run_claims", dependencies=AGENT
)
def list_run_claims(run_id: int, database: Read) -> list[str]:
    """List the ids of a run's claims, in the order it works them."""
    return runs.claim_ids(database, run_id)


@app.post("/api/runs/{run_id}/heard", operation_id="run_heard", dependencies=AGENT)
def run_heard(run_id: int, database: Autocommit) -> None:
    """Note that the agent is still working a run, or tell it the run has ended."""
    runs.heard(database, run_id)


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run", dependencies=AGENT)
async def finish_run(run_id: int, body: FinishIn, request: Request) -> None:
    """Mark a running run as finished, once the judge has graded it, or as stopped."""
    graded = Graded({})
    # One cut short has claims the agent never reached, so it isn't graded.
    if body.status == "finished":
        claims = await in_turn(request, lambda db: runs.to_grade(db, run_id))
        if claims:
            graded = await judge.grade(claims)
    await in_turn(request, lambda db: runs.finish(db, run_id, body, graded))


@app.post(
    "/api/dispatches", operation_id="start_dispatch", status_code=HTTPStatus.ACCEPTED
)
async def start_dispatch(body: DispatchIn, _: SignedIn, request: Request) -> Run:
    """Start a dispatch of the queue, with up to N claim agents at once."""
    return await starting.start_run(
        request, kind="dispatch", claim_set=None, tiny=False, **body.model_dump()
    )


@app.get(
    "/api/dispatches/latest", operation_id="get_latest_dispatch", dependencies=HANDLER
)
def get_latest_dispatch(database: Read) -> Dispatch | None:
    """Get the latest dispatch with its claims and summary, or null before any."""
    return runs.latest_dispatch(database)


@app.post(
    "/api/evaluations", operation_id="start_evaluation", status_code=HTTPStatus.ACCEPTED
)
async def start_evaluation(body: EvaluationIn, _: SignedIn, request: Request) -> Run:
    """Start an evaluation of a labelled set, with up to N claim agents at once."""
    return await starting.start_run(request, kind="evaluation", **body.model_dump())


@app.get("/api/evaluations", operation_id="list_evaluations", dependencies=HANDLER)
def list_evaluations(database: Read) -> list[EvaluationSummary]:
    """List the evaluations, newest first, with their measures once they end."""
    return runs.list_evaluations(database)


@app.get(
    "/api/evaluations/{run_id}", operation_id="get_evaluation", dependencies=HANDLER
)
def get_evaluation(run_id: int, database: Read) -> Evaluation:
    """Get one evaluation, with each claim beside the handler's decision."""
    found = runs.evaluation(database, run_id)
    if found is None:
        raise not_found(f"Evaluation {run_id}")
    return found


# With no startup hook, so nothing seeds the database from Lambda.
handler = Mangum(app, lifespan="off")
