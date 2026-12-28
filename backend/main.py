"""The UnderCover backend."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from contextlib import (
    AbstractAsyncContextManager,
    asynccontextmanager,
    contextmanager,
    nullcontext,
)
from dataclasses import dataclass, replace
from http import HTTPStatus
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from sqlalchemy import Connection, RowMapping, Table, insert, select, update
from sqlalchemy.exc import IntegrityError

from backend import agent_service, db, runs
from backend.models import (
    Claim,
    ClaimHistory,
    ClaimSummary,
    Contents,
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
    PayoutIn,
    Policy,
    ReleaseIn,
    Run,
    RunIn,
    Section,
    SectionHeading,
    SectionMatch,
    SignOff,
    SignOffIn,
    Status,
    Step,
    StepIn,
    StepsIn,
    Stopped,
    Text,
    WorkPeriod,
)
from backend.payout import Rules, calculate

# A claim that fails this many times is left for a handler.
MAX_ATTEMPTS = 2

# The documents the agent looks up, by the name in the API: stored name, title.
DOCUMENTS = {
    "wording": ("policy_wording", "Policy wording"),
    "manual": ("claims_manual", "Claims manual"),
}

INSTRUCTIONS = Path(__file__).resolve().parent / "instructions" / "claim.md"


def turns_for(connections: int) -> AbstractAsyncContextManager[None]:
    """Let as many requests use the database at once as there are connections."""
    return asyncio.Semaphore(connections)


@asynccontextmanager
async def lifespan(backend: FastAPI) -> AsyncIterator[None]:
    db.init()
    postgres = db.is_postgres(db.database_url())
    backend.state.turns = turns_for(db.POOL_SIZE) if postgres else nullcontext()
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)


async def turn(request: Request) -> AsyncIterator[None]:
    """Wait for a turn to use the database, before taking a thread. FastAPI runs
    requests on 40 threads. If requests waited for a connection on those, a busy
    dispatch would fill them, and the requests holding the connections would have no
    thread to finish on."""
    async with request.app.state.turns:
        yield


Turn = Annotated[None, Depends(turn)]


def get_db(_: Turn) -> Iterator[Connection]:
    """Yield a connection for one request, committing if it succeeds."""
    with db.session() as database:
        yield database


def get_autocommit_db(_: Turn) -> Iterator[Connection]:
    """Yield a connection in autocommit, for a request that only reads or that
    writes with one statement: on Supabase a transaction's `BEGIN` and `COMMIT` would
    each cost a round trip. The pool puts the connection back as it was."""
    with db.engine().connect() as database:
        yield database.execution_options(isolation_level="AUTOCOMMIT")


Db = Annotated[Connection, Depends(get_db)]
# For operations that only read.
Read = Annotated[Connection, Depends(get_autocommit_db)]
# For operations that write with one statement, which needs no transaction.
OneWrite = Annotated[Connection, Depends(get_autocommit_db)]


def not_found(what: str) -> HTTPException:
    return HTTPException(HTTPStatus.NOT_FOUND, f"{what} not found")


def conflict(message: str) -> HTTPException:
    return HTTPException(HTTPStatus.CONFLICT, message)


def money(amount: float) -> str:
    return f"${amount:,.2f}"


def load(database: Connection, table: str, key: str, value: str) -> Any:
    """Return the stored JSON body of one record, or None."""
    records = db.KEYED[table]
    body = database.execute(
        select(records.c.body).where(records.c[key] == value)
    ).scalar_one_or_none()
    return json.loads(body) if body else None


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


def decision_of(database: Connection, claim_id: str) -> Decision | None:
    row = one(database, db.decisions, claim_id)
    return Decision.model_validate(dict(row)) if row else None


def sign_off_of(database: Connection, claim_id: str) -> SignOff | None:
    row = one(database, db.sign_offs, claim_id)
    return SignOff.model_validate(dict(row)) if row else None


def approval_limit(database: Connection) -> float:
    return json.loads(db.document(database, "company"))["payout_approval_limit"]


def set_status(database: Connection, claim_id: str, status: Status) -> None:
    database.execute(
        update(db.claims).where(db.claims.c.claim_id == claim_id).values(status=status)
    )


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
    set_status(database, claim_id, "decided")
    return payment


@dataclass(frozen=True)
class Record:
    """A claim as stored, with its decision, payment and sign-off, and the
    approval limit: everything a claim's reply needs."""

    row: dict[str, Any]
    decision: Decision | None
    payment: Payment | None
    sign_off: SignOff | None
    limit: float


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
    query is a round trip."""
    c, d, p, s = db.claims, db.decisions, db.payments, db.sign_offs
    company = (
        select(db.documents.c.body)
        .where(db.documents.c.name == "company")
        .scalar_subquery()
    )
    row = (
        database.execute(
            select(c, *joined(d), *joined(p), *joined(s), company.label("company"))
            .select_from(
                c.outerjoin(d, d.c.claim_id == c.c.claim_id)
                .outerjoin(p, p.c.claim_id == c.c.claim_id)
                .outerjoin(s, s.c.claim_id == c.c.claim_id)
            )
            .where(c.c.claim_id == claim_id)
        )
        .mappings()
        .first()
    )
    if not row:
        raise not_found(f"Claim {claim_id}")
    return Record(
        row={column.name: row[column.name] for column in c.c},
        decision=part(row, d, Decision),
        payment=part(row, p, Payment),
        sign_off=part(row, s, SignOff),
        limit=json.loads(row["company"])["payout_approval_limit"],
    )


def claim_of(record: Record) -> Claim:
    decision, payment, signed = record.decision, record.payment, record.sign_off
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
    add_steps(database, claim_id, [StepIn(kind="error", content=error)])
    set_status(
        database, claim_id, "needs_handler" if attempts >= MAX_ATTEMPTS else "waiting"
    )
    # The next attempt starts afresh, on a thread of its own.
    database.execute(
        update(db.claims).where(db.claims.c.claim_id == claim_id).values(thread_id=None)
    )


def sections(database: Connection, name: str) -> list[Section]:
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


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@app.get("/api/claims", operation_id="list_claims")
def list_claims(database: Read) -> list[ClaimSummary]:
    """List every claim in the queue, in queue order, with where it stands."""
    c, cu, d = db.claims, db.customers, db.decisions
    rows = database.execute(
        select(
            c.c.body,
            c.c.status,
            cu.c.body.label("customer"),
            d.c.decision,
            d.c.payout,
        )
        .join(cu, cu.c.customer_id == c.c.customer_id)
        .outerjoin(d, d.c.claim_id == c.c.claim_id)
        .where(c.c.evaluation_id.is_(None))
        .order_by(c.c.position)
    ).mappings()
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
def get_claim(claim_id: str, database: Read) -> Claim:
    """Get one claim in full, with its decision and payment if it has them."""
    return build_claim(database, claim_id)


@app.get("/api/policies/{policy_id}", operation_id="get_policy")
def get_policy(policy_id: str, database: Read) -> Policy:
    """Get one policy, with the limits of its plan."""
    policy = load(database, "policies", "policy_id", policy_id)
    if policy is None:
        raise not_found(f"Policy {policy_id}")
    plan = load(database, "plans", "plan", policy["plan"])
    return Policy(**policy, plan_details=plan)


@app.get("/api/customers/{customer_id}/history", operation_id="get_claim_history")
def get_claim_history(customer_id: str, database: Read) -> ClaimHistory:
    """Get a customer's earlier claims, without their contact details."""
    customer = load(database, "customers", "customer_id", customer_id)
    if customer is None:
        raise not_found(f"Customer {customer_id}")
    return ClaimHistory.model_validate(customer)


@app.get("/api/documents", operation_id="get_contents")
def get_contents(database: Read) -> list[Contents]:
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
    query: Annotated[str, Query(min_length=1)], database: Read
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
def get_section(document_name: str, number: str, database: Read) -> Section:
    """Read one numbered section of the policy wording or the claims manual."""
    for section in sections(database, document_name):
        if section.number == number:
            return section
    raise not_found(f"Section {number} of the {document_name}")


@app.get("/api/handlers", operation_id="list_handlers")
def list_handlers(database: Read) -> list[Handler]:
    """List the claims handlers who can sign off payouts."""
    rows = database.execute(
        select(db.handlers.c.body).order_by(db.handlers.c.handler_id)
    ).scalars()
    return [Handler.model_validate_json(body) for body in rows]


@app.get("/api/instructions", operation_id="get_instructions")
def get_instructions() -> Text:
    """Get the claim agent's instructions."""
    return Text(text=INSTRUCTIONS.read_text(encoding="utf-8"))


@app.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str, database: Db) -> Claim:
    """Count a new attempt at a claim, on a new thread, before the agent works it."""
    row = claim_row(database, claim_id)
    if row["status"] not in {"waiting", "in_progress"}:
        raise conflict(f"Claim {claim_id} is {row['status']} and can't be worked again")
    attempt = row["attempts"] + 1
    # Random, so a thread id is never used twice, even after a reseed.
    thread_id = f"{claim_id}-{attempt}-{uuid4().hex[:6]}"
    database.execute(
        update(db.claims)
        .where(db.claims.c.claim_id == claim_id)
        .values(status="in_progress", attempts=attempt, thread_id=thread_id)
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


@app.post("/api/claims/{claim_id}/steps", operation_id="record_steps")
def record_steps(claim_id: str, body: StepsIn, database: OneWrite) -> list[Step]:
    """Record steps the agent took on a claim, in order."""
    with known(f"Claim {claim_id}"):
        return add_steps(database, claim_id, body.steps)


@app.post("/api/claims/{claim_id}/model-calls", operation_id="record_model_call")
def record_model_call(claim_id: str, body: ModelCallIn, database: Db) -> list[Step]:
    """Record a model call's tokens and cost, with the steps it led to."""
    with known(f"Claim {claim_id} or run {body.run_id}"):
        database.execute(
            insert(db.model_calls).values(
                claim_id=claim_id,
                created_at=db.now(),
                **body.model_dump(exclude={"steps"}),
            )
        )
        return add_steps(database, claim_id, body.steps)


@app.post("/api/claims/{claim_id}/work", operation_id="record_work")
def record_work(claim_id: str, period: WorkPeriod, database: OneWrite) -> WorkPeriod:
    """Record a stretch of the agent's work on a claim, once it has ended."""
    with known(f"Claim {claim_id} or run {period.run_id}"):
        database.execute(
            insert(db.work_periods).values(claim_id=claim_id, **period.model_dump())
        )
    return period


@app.get("/api/claims/{claim_id}/steps", operation_id="list_steps")
def list_steps(claim_id: str, database: Read) -> list[Step]:
    """List the steps the agent took on a claim, oldest first."""
    claim_row(database, claim_id)
    rows = database.execute(
        select(db.steps)
        .where(db.steps.c.claim_id == claim_id)
        .order_by(db.steps.c.step_id)
    ).mappings()
    return [Step.model_validate(dict(r)) for r in rows]


@app.post("/api/claims/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, decision: DecisionIn, database: Db) -> Claim:
    """Record a decision on a claim in progress: approve, decline or refer."""
    status = claim_row(database, claim_id)["status"]
    earlier = decision_of(database, claim_id)
    # After a restart the agent may send a decision again: that one is done.
    if earlier and (earlier.decision, earlier.payout) == (
        decision.decision,
        round(decision.payout, 2),
    ):
        return build_claim(database, claim_id)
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
        insert(db.decisions).values(
            claim_id=claim_id,
            decision=decision.decision,
            payout=payout,
            reason=decision.reason,
            policy_section=decision.policy_section,
            decided_at=db.now(),
        )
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
    record = read_claim(database, claim_id)
    decision, paid, signed = record.decision, record.payment, record.sign_off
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
    if decision.payout > record.limit and signed is None:
        raise conflict(
            f"A payout over {money(record.limit)} needs a handler's sign-off. "
            "The claim is waiting for sign-off, "
            "and the payment is made when a handler signs off."
        )
    made = record_payment(database, claim_id, decision.payout, signed)
    return claim_of(with_status(record, "decided", payment=made))


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off")
def sign_off(
    claim_id: str, body: SignOffIn, database: Db, tasks: BackgroundTasks
) -> Claim:
    """Sign off an approved payout waiting for a handler; the agent then pays it."""
    record = read_claim(database, claim_id)
    status, decision = record.row["status"], record.decision
    if record.row["evaluation_id"] is not None:
        raise conflict(
            f"Claim {claim_id} is a copy made for an evaluation, "
            "so nobody can sign it off"
        )
    handler = load(database, "handlers", "handler_id", body.handler_id)
    if handler is None:
        raise not_found(f"Handler {body.handler_id}")
    if (
        status not in {"awaiting_signoff", "needs_handler"}
        or decision is None
        or decision.decision != "approve"
        or record.payment
        or record.sign_off
    ):
        raise conflict(f"Claim {claim_id} is {status}, not waiting for sign-off")
    if decision.payout > record.limit and not handler["can_approve_over_limit"]:
        raise HTTPException(
            HTTPStatus.FORBIDDEN,
            f"{handler['name']} can't sign off payouts over the limit",
        )
    signed = SignOff(handler_id=body.handler_id, signed_off_at=db.now())
    database.execute(insert(db.sign_offs).values(claim_id=claim_id, **dict(signed)))
    # In progress until the agent has paid it.
    set_status(database, claim_id, "in_progress")
    # The agent hears of the sign-off only once it is saved. FastAPI runs a
    # background task before the request's own commit, so commit here.
    database.commit()
    tasks.add_task(agent_service.resume_claim, claim_id)
    return claim_of(with_status(record, "in_progress", sign_off=signed))


@app.post("/api/runs", operation_id="create_run")
def create_run(body: RunIn, database: Db) -> Run:
    """Create a run for the agent's service, with the claims it will work."""
    return runs.create(database, body)


@app.get("/api/runs/{run_id}/claims", operation_id="list_run_claims")
def list_run_claims(run_id: int, database: Read) -> list[str]:
    """List the ids of a run's claims, in the order it works them."""
    return runs.claim_ids(database, run_id)


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, body: FinishIn, database: OneWrite) -> Stopped:
    """Mark a running run as finished, or as stopped partway."""
    ended = runs.end(database, body.status, run_id)
    if not ended:
        raise conflict(f"Run {run_id} isn't running")
    return Stopped(stopped=ended)


@app.post("/api/runs/stop", operation_id="stop_open_runs")
def stop_open_runs(database: OneWrite) -> Stopped:
    """Mark every run still running as stopped, as the agent's service starts."""
    return Stopped(stopped=runs.end(database, "stopped"))


@app.post(
    "/api/dispatches", operation_id="start_dispatch", status_code=HTTPStatus.ACCEPTED
)
def start_dispatch(body: DispatchIn) -> DispatchIn:
    """Start a dispatch of the queue, with up to N claim agents at once."""
    agent_service.start("/dispatches", body.model_dump())
    return body


@app.get("/api/dispatches/latest", operation_id="get_latest_dispatch")
def get_latest_dispatch(database: Read) -> Dispatch | None:
    """Get the latest dispatch with its claims and summary, or null before any."""
    return runs.latest_dispatch(database)


@app.post(
    "/api/evaluations", operation_id="start_evaluation", status_code=HTTPStatus.ACCEPTED
)
def start_evaluation(body: EvaluationIn) -> EvaluationIn:
    """Start an evaluation of a labelled set, with up to N claim agents at once."""
    agent_service.start("/evaluations", body.model_dump())
    return body


@app.get("/api/evaluations", operation_id="list_evaluations")
def list_evaluations(database: Read) -> list[EvaluationSummary]:
    """List the evaluations, newest first, with their measures once they end."""
    return runs.list_evaluations(database)


@app.get("/api/evaluations/{run_id}", operation_id="get_evaluation")
def get_evaluation(run_id: int, database: Read) -> Evaluation:
    """Get one evaluation, with each claim beside the handler's decision."""
    found = runs.evaluation(database, run_id)
    if found is None:
        raise not_found(f"Evaluation {run_id}")
    return found
