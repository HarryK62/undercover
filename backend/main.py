"""The UnderCover backend. A web server runs `app`, and AWS Lambda calls `handler`."""

import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, replace
from http import HTTPStatus
from typing import Annotated, Any
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from mangum import Mangum
from sqlalchemy import Connection, RowMapping, Table, insert, select, update
from sqlalchemy.exc import IntegrityError

from backend import (
    agent_document,
    agent_service,
    configuration,
    db,
    judge,
    records,
    round_routes,
    rounds,
    routes,
    runs,
    settings,
)
from backend.auth import AGENT, AGENT_OR_HANDLER, HANDLER, SignedIn
from backend.judge import Graded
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
    Status,
    Step,
    StepIn,
    StepsIn,
    Stopped,
    WorkPeriod,
)
from backend.pages import serve_pages
from backend.payout import Rules, calculate
from backend.records import Known, Records
from backend.requests import (
    Autocommit,
    Db,
    Read,
    conflict,
    gone,
    in_turn,
    new_turns,
    not_found,
)

# A claim that fails this many times is left for a handler.
MAX_ATTEMPTS = 2

# The documents the agent looks up, by the name in the API: stored name, title.
DOCUMENTS = {
    "wording": ("policy_wording", "Policy wording"),
    "manual": ("claims_manual", "Claims manual"),
}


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
    """A claim as stored, with its decision, payment and sign-off, and the approval
    limit it is held to: the one it was decided under, or today's."""

    row: dict[str, Any]
    decision: Decision | None
    payment: Payment | None
    sign_off: SignOff | None
    limit: float
    # The improver's round an evaluation's copy is part of, if any.
    round_id: int | None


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
    r = db.runs
    limit = (
        select(db.settings.c.value)
        .where(db.settings.c.name == "approval_limit")
        .scalar_subquery()
    )
    row = (
        database.execute(
            select(
                c,
                *joined(d),
                *joined(p),
                *joined(s),
                limit.label("limit"),
                r.c.round_id,
            )
            .select_from(
                c.outerjoin(d, d.c.claim_id == c.c.claim_id)
                .outerjoin(p, p.c.claim_id == c.c.claim_id)
                .outerjoin(s, s.c.claim_id == c.c.claim_id)
                .outerjoin(r, r.c.run_id == c.c.evaluation_id)
            )
            .where(c.c.claim_id == claim_id)
        )
        .mappings()
        .first()
    )
    if not row:
        raise not_found(f"Claim {claim_id}")
    decision = part(row, d, Decision)
    return Record(
        row={column.name: row[column.name] for column in c.c},
        decision=decision,
        payment=part(row, p, Payment),
        sign_off=part(row, s, SignOff),
        limit=decision.approval_limit if decision else row["limit"],
        round_id=row["round_id"],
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


def sections(known: Records, name: str) -> list[Section]:
    """Split a document into its numbered `##` sections."""
    if name not in DOCUMENTS:
        raise not_found(f"Document {name}")
    parts = known.documents[DOCUMENTS[name][0]].split("\n## ")[1:]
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


@app.get("/api/documents", operation_id="get_contents", dependencies=AGENT)
def get_contents(known: Known) -> list[Contents]:
    """List the numbered sections of the policy wording and the claims manual."""
    return [
        Contents.model_validate(
            {
                "document": name,
                "title": title,
                "sections": [
                    SectionHeading(number=s.number, title=s.title)
                    for s in sections(known, name)
                ],
            }
        )
        for name, (_, title) in DOCUMENTS.items()
    ]


@app.get("/api/documents/search", operation_id="search_documents", dependencies=AGENT)
def search_documents(
    query: Annotated[str, Query(min_length=1)], known: Known
) -> list[SectionMatch]:
    """Find the sections of the wording and the manual containing a word or phrase."""
    wanted = query.lower()
    matches = []
    for name in DOCUMENTS:
        for section in sections(known, name):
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


@app.get(
    "/api/documents/{document_name}/sections/{number}",
    operation_id="read_section",
    dependencies=AGENT,
)
def read_section(document_name: str, number: str, known: Known) -> Section:
    """Read one numbered section of the policy wording or the claims manual."""
    for section in sections(known, document_name):
        if section.number == number:
            return section
    raise not_found(f"Section {number} of the {document_name}")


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
def start_claim(claim_id: str, database: Db) -> Claim:
    """Count a new attempt at a claim, on a new thread, before the agent works it."""
    record = read_claim(database, claim_id)
    status = record.row["status"]
    if status not in {"waiting", "in_progress"}:
        raise conflict(f"Claim {claim_id} is {status} and can't be worked again")
    if record.round_id is not None:
        rounds.check_claim(database, record.round_id)
    attempt = record.row["attempts"] + 1
    # Random, so a thread id is never used twice, even after a reseed.
    thread_id = f"{claim_id}-{attempt}-{uuid4().hex[:6]}"
    started = {"status": "in_progress", "attempts": attempt, "thread_id": thread_id}
    database.execute(
        update(db.claims).where(db.claims.c.claim_id == claim_id).values(**started)
    )
    return claim_of(replace(record, row={**record.row, **started}))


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
            raise gone(f"The round of run {body.run_id} has ended")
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


@app.post(
    "/api/claims/{claim_id}/decision",
    operation_id="record_decision",
    dependencies=AGENT,
)
def record_decision(claim_id: str, decision: DecisionIn, database: Db) -> Claim:
    """Record a decision on a claim in progress: approve, decline or refer."""
    record = read_claim(database, claim_id)
    status, earlier = record.row["status"], record.decision
    # After a restart the agent may send a decision again: that one is done.
    if earlier and (earlier.decision, earlier.payout) == (
        decision.decision,
        round(decision.payout, 2),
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
    if approve and decision.payout <= 0:
        raise HTTPException(
            HTTPStatus.UNPROCESSABLE_ENTITY, "An approval needs a payout above zero"
        )
    if not approve and decision.payout != 0:
        raise HTTPException(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            f"A {decision.decision} has a payout of zero",
        )
    made = Decision(
        **{**decision.model_dump(), "payout": round(decision.payout, 2)},
        approval_limit=record.limit,
        decided_at=db.now(),
    )
    database.execute(insert(db.decisions).values(claim_id=claim_id, **dict(made)))
    if not approve:
        status = "decided"
    elif made.payout > record.limit:
        status = "awaiting_signoff"
    if status != "in_progress":
        set_status(database, claim_id, status)
    return claim_of(with_status(record, status, decision=made))


@app.post(
    "/api/claims/{claim_id}/payout", operation_id="calculate_payout", dependencies=AGENT
)
def calculate_payout(
    claim_id: str, body: PayoutIn, database: Read, known: Known
) -> Payout:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    record = read_claim(database, claim_id)
    policy = known.policies[json.loads(record.row["body"])["policy_id"]]
    rules = Rules(
        json.loads(known.documents["plans"]),
        json.loads(known.documents["company"]),
        record.limit,
    )
    return calculate(policy, body.benefit, body.lines, body.paid_by_others, rules)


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
    set_status(database, claim_id, "awaiting_signoff")
    return claim_of(with_status(record, "awaiting_signoff"))


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off")
def sign_off(
    claim_id: str, handler: SignedIn, database: Db, tasks: BackgroundTasks
) -> Claim:
    """Sign off an approved payout waiting for a handler, which pays it."""
    record = read_claim(database, claim_id)
    status, decision = record.row["status"], record.decision
    if record.row["evaluation_id"] is not None:
        raise conflict(
            f"Claim {claim_id} is a copy made for an evaluation, "
            "so nobody can sign it off"
        )
    if (
        status not in {"awaiting_signoff", "needs_handler"}
        or decision is None
        or decision.decision != "approve"
        or record.payment
        or record.sign_off
    ):
        raise conflict(f"Claim {claim_id} is {status}, not waiting for sign-off")
    if decision.payout > record.limit and not handler.can_approve_over_limit:
        raise HTTPException(
            HTTPStatus.FORBIDDEN,
            f"{handler.name} can't sign off payouts over the limit",
        )
    signed = SignOff(handler_id=handler.handler_id, signed_off_at=db.now())
    database.execute(insert(db.sign_offs).values(claim_id=claim_id, **dict(signed)))
    paid = record_payment(database, claim_id, decision.payout, signed)
    # The agent hears of the sign-off only once it is saved. FastAPI runs a
    # background task before the request's own commit, so commit here.
    database.commit()
    tasks.add_task(agent_service.resume_claim, claim_id)
    return claim_of(with_status(record, "decided", sign_off=signed, payment=paid))


@app.post("/api/runs", operation_id="create_run", dependencies=AGENT)
def create_run(body: RunIn, database: Db, known: Known) -> Run:
    """Create a run for the agent's service, with the claims it will work."""
    if body.round_id is None or body.claim_set is None:
        used = configuration.current(database)
    else:
        used = rounds.config_for(database, known, body.round_id, body.claim_set)
    return runs.create(database, body, used)


@app.get(
    "/api/runs/{run_id}/claims", operation_id="list_run_claims", dependencies=AGENT
)
def list_run_claims(run_id: int, database: Read) -> list[str]:
    """List the ids of a run's claims, in the order it works them."""
    return runs.claim_ids(database, run_id)


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run", dependencies=AGENT)
async def finish_run(run_id: int, body: FinishIn, request: Request) -> Stopped:
    """Mark a running run as finished, once the judge has graded it, or as stopped."""
    graded = Graded({})
    # One cut short has claims the agent never reached, so it isn't graded.
    if body.status == "finished":
        claims = await in_turn(request, lambda db: runs.to_grade(db, run_id))
        if claims:
            graded = await judge.grade(claims)
    ended = await in_turn(
        request, lambda db: runs.finish(db, run_id, body.status, graded)
    )
    if not ended:
        raise conflict(f"Run {run_id} isn't running")
    return Stopped(stopped=ended)


@app.post("/api/runs/stop", operation_id="stop_open_runs", dependencies=AGENT)
def stop_open_runs(database: Db) -> Stopped:
    """Mark every run still running as stopped, as the agent's service starts, and
    every round it was working on."""
    rounds.stop_working(database)
    return Stopped(stopped=runs.end(database, "stopped"))


@app.post(
    "/api/dispatches", operation_id="start_dispatch", status_code=HTTPStatus.ACCEPTED
)
def start_dispatch(body: DispatchIn, _: SignedIn) -> DispatchIn:
    """Start a dispatch of the queue, with up to N claim agents at once."""
    agent_service.start("/dispatches", body.model_dump())
    return body


@app.get(
    "/api/dispatches/latest", operation_id="get_latest_dispatch", dependencies=HANDLER
)
def get_latest_dispatch(database: Read) -> Dispatch | None:
    """Get the latest dispatch with its claims and summary, or null before any."""
    return runs.latest_dispatch(database)


@app.post(
    "/api/evaluations", operation_id="start_evaluation", status_code=HTTPStatus.ACCEPTED
)
def start_evaluation(body: EvaluationIn, _: SignedIn) -> EvaluationIn:
    """Start an evaluation of a labelled set, with up to N claim agents at once."""
    agent_service.start("/evaluations", body.model_dump())
    return body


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
