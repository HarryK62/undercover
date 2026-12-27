"""The shapes the API takes and returns."""

from typing import Literal

from pydantic import BaseModel, Field

Status = Literal[
    "waiting", "in_progress", "awaiting_signoff", "decided", "needs_handler"
]
DecisionKind = Literal["approve", "decline", "refer"]
StepKind = Literal["tool_call", "tool_result", "read", "reply", "error", "payment"]
TodoStatus = Literal["pending", "in_progress", "completed", "left_for_handler"]


class Item(BaseModel):
    description: str
    category: str
    amount: float


class Document(BaseModel):
    name: str
    type: str
    content: str


class DecisionIn(BaseModel):
    decision: DecisionKind
    payout: float = Field(ge=0)
    reason: str = Field(min_length=1)
    policy_section: str = Field(min_length=1)


class Decision(DecisionIn):
    decided_at: str


class Payment(BaseModel):
    amount: float
    signed_off_by: str | None
    signed_off_at: str | None
    paid_at: str


class SignOff(BaseModel):
    handler_id: str
    signed_off_at: str


class ClaimSummary(BaseModel):
    claim_id: str
    customer_name: str
    claim_type: str
    summary: str
    amount_claimed: float
    submitted_on: str
    status: Status
    decision: DecisionKind | None
    payout: float | None


class Claim(BaseModel):
    claim_id: str
    policy_id: str
    customer_id: str
    claim_type: str
    submitted_on: str
    incident_date: str
    incident_location: str
    summary: str
    story: str
    items: list[Item]
    amount_claimed: float
    documents: list[Document]
    status: Status
    attempts: int
    thread_id: str | None
    decision: Decision | None
    needs_sign_off: bool
    sign_off: SignOff | None
    payment: Payment | None


class Trip(BaseModel):
    destination: str
    departs_on: str
    returns_on: str
    trip_cost: float


class Plan(BaseModel):
    plan: str
    name: str
    trip_cancellation_max: float
    trip_delay_waiting_hours: float
    trip_delay_max: float
    baggage_delay_waiting_hours: float
    baggage_delay_max: float
    baggage_max: float
    per_item_limit: float
    passport_max: float
    emergency_medical_max: float
    deductible: float


class Policy(BaseModel):
    policy_id: str
    customer_id: str
    plan: str
    add_ons: list[str]
    purchased_on: str
    sold_through: str
    trip: Trip
    travelers: list[str]
    status: str
    plan_details: Plan


class PreviousClaim(BaseModel):
    claim_id: str
    filed_on: str
    incident_date: str
    claim_type: str
    summary: str
    outcome: str
    amount_paid: float


class ClaimHistory(BaseModel):
    customer_id: str
    customer_since: str
    previous_claims: list[PreviousClaim]


class Text(BaseModel):
    text: str


DocumentName = Literal["wording", "manual"]


class SectionHeading(BaseModel):
    number: str
    title: str


class Contents(BaseModel):
    document: DocumentName
    title: str
    sections: list[SectionHeading]


class Section(SectionHeading):
    document: DocumentName
    text: str


class SectionMatch(SectionHeading):
    document: DocumentName
    excerpts: list[str]


class Handler(BaseModel):
    handler_id: str
    name: str
    role: str
    can_approve_over_limit: bool


class StepIn(BaseModel):
    kind: StepKind
    content: str = Field(min_length=1)


class Step(StepIn):
    step_id: int
    created_at: str


class StepsIn(BaseModel):
    steps: list[StepIn] = Field(min_length=1)


class ModelCallIn(BaseModel):
    run_id: int | None
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost: float = Field(ge=0)
    steps: list[StepIn]


class WorkPeriod(BaseModel):
    run_id: int | None
    started_at: str
    seconds: float = Field(ge=0)


class PaymentIn(BaseModel):
    amount: float = Field(gt=0)


class SignOffIn(BaseModel):
    handler_id: str


class ReleaseIn(BaseModel):
    error: str = Field(min_length=1)


class Todo(BaseModel):
    content: str = Field(min_length=1)
    status: TodoStatus


class TodosIn(BaseModel):
    todos: list[Todo]


class RunIn(BaseModel):
    cap: int = Field(ge=0)


class FinishIn(BaseModel):
    summary: str = Field(min_length=1)


Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]
LineKind = Literal[
    "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
]


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str = Field(min_length=1)
    amount: float = Field(ge=0)
    quantity: int = Field(ge=1)
    kind: LineKind
    nights: int = Field(ge=0)
    hours: float = Field(ge=0)


class PayoutIn(BaseModel):
    benefit: Benefit
    lines: list[Line]
    paid_by_others: float = Field(ge=0)


class PayoutStep(BaseModel):
    step: str
    amount: float


class Payout(BaseModel):
    calculation: list[PayoutStep]
    payout: float
    needs_sign_off: bool


class Run(BaseModel):
    run_id: int
    cap: int
    todos: list[Todo]
    summary: str | None
    started_at: str
    finished_at: str | None
