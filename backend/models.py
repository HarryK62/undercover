"""The shapes the API takes and returns."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

Status = Literal[
    "waiting",
    "in_progress",
    "awaiting_signoff",
    "sent_back",
    "decided",
    "needs_handler",
]
DecisionKind = Literal["approve", "decline", "refer"]
StepKind = Literal[
    "check",
    "tool_call",
    "tool_result",
    "lookup",
    "memory_search",
    "memory_save",
    "refusal",
    "reply",
    "error",
    "payment",
    "sent_back",
    "amended",
]
RunKind = Literal["dispatch", "evaluation"]
ClaimSet = Literal["evaluation", "held_out"]
RunStatus = Literal["running", "finished", "stopped"]


class Item(BaseModel):
    description: str
    category: str
    amount: float


class Document(BaseModel):
    name: str
    type: str
    content: str


class DecisionIn(BaseModel):
    """A decision to record. `record_decision` checks it against section 14 of the
    claims manual, so that a refusal can say so."""

    decision: DecisionKind
    payout: float
    reason: str
    section: str
    decided_by: str


class PayoutStep(BaseModel):
    step: str
    amount: float


class Calculation(BaseModel):
    """How a payout was worked out, line by line."""

    lines: list[PayoutStep]
    payout: float


class Decision(DecisionIn):
    calculation: Calculation | None
    manual_version: str
    approval_limit: float
    decided_at: str


class Payment(BaseModel):
    amount: float
    signed_off_by: str | None
    signed_off_at: str | None
    paid_at: str


class SignOff(BaseModel):
    handler_id: str
    signed_off_at: str


class SentBack(BaseModel):
    """A decision a handler sent back, with the note saying what to look at again."""

    sent_back_id: int
    decision: Decision
    note: str
    # The handler's name.
    sent_by: str
    sent_at: str


class Amendment(BaseModel):
    """What the agent had recorded on a claim that a handler then amended or settled."""

    decision: Decision
    # The agent's calculation, if it had made one.
    calculation: Calculation | None
    # The handler's name.
    amended_by: str
    amended_at: str


class AmendableLine(PayoutStep):
    """An amount a handler may lower or leave out, by its number."""

    line: int


class Amendable(BaseModel):
    """The calculation a handler may amend, without its deductions, which follow."""

    lines: list[AmendableLine]
    payout: float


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
    # The earlier decisions handlers sent back, oldest first.
    sent_back: list[SentBack]
    # Set once a handler has amended or settled it, or while one may amend it.
    amendment: Amendment | None
    to_amend: Amendable | None
    # The evaluation this copy was made for, if it is one.
    evaluation_id: int | None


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


class PolicyRecord(BaseModel):
    policy_id: str
    customer_id: str
    plan: str
    add_ons: list[str]
    purchased_on: str
    sold_through: str
    trip: Trip
    travelers: list[str]
    status: str


class Policy(PolicyRecord):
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


class Customer(ClaimHistory):
    """A customer, without their contact details or date of birth."""

    name: str
    policies: list[PolicyRecord]
    # Their claims in our queue.
    claims: list[ClaimSummary]


class Handler(BaseModel):
    handler_id: str
    name: str
    role: str
    can_approve_over_limit: bool


class Source(BaseModel):
    """A file of the context layer, and where it comes from."""

    file: str
    system: str
    owner: str
    reviewed: str


class StepIn(BaseModel):
    kind: StepKind
    content: str = Field(min_length=1)
    # The files a lookup's answer came from. No other step has any.
    sources: list[Source]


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
    seconds: float = Field(ge=0)
    steps: list[StepIn]


class WorkPeriod(BaseModel):
    run_id: int | None
    started_at: str
    seconds: float = Field(ge=0)


class PaymentIn(BaseModel):
    amount: float = Field(gt=0)


class ReleaseIn(BaseModel):
    error: str = Field(min_length=1)


class SendBackIn(BaseModel):
    note: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


class LineChange(BaseModel):
    """A lower amount for a line of the calculation, or zero to leave it out."""

    line: int
    amount: float = Field(ge=0)


class AmendmentIn(BaseModel):
    changes: list[LineChange]
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


class ConfirmedAmendmentIn(AmendmentIn):
    # What the handler was told it pays.
    payout: float


class StartIn(BaseModel):
    # The run it is worked in, if any.
    run_id: int | None


class TakeIn(StartIn):
    # Whether a handler's answer has just resumed the claim, outside any dispatch.
    resuming: bool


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


class Payout(BaseModel):
    calculation: list[PayoutStep]
    payout: float
    needs_sign_off: bool


class SettlementIn(BaseModel):
    """A handler's own decision on a claim the agent referred to them."""

    decision: Literal["approve", "decline"]
    # What an approval covers. None for a decline.
    covered: PayoutIn | None
    # The part of the policy wording it relies on.
    section: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


class ConfirmedSettlementIn(SettlementIn):
    # What the handler was told it pays: nothing for a decline.
    payout: float


class DispatchIn(BaseModel):
    agents: int = Field(ge=1, le=25)


class EvaluationIn(DispatchIn):
    claim_set: ClaimSet
    tiny: bool


class RunIn(DispatchIn):
    """A run to create. A dispatch has no set, and is never tiny."""

    kind: RunKind
    claim_set: ClaimSet | None
    tiny: bool
    # The improver's round an evaluation is part of, if any.
    round_id: int | None


class RoundRunIn(DispatchIn):
    """One of a round's evaluations, which the agent creates as it goes."""

    claim_set: ClaimSet
    round_id: int


class Run(RunIn):
    """A run, with the version of the claim agent it used, which we choose."""

    run_id: int
    version: int
    model: str
    reasoning_effort: str
    status: RunStatus
    # Why it stopped, if it did.
    stop_reason: str | None
    started_at: str
    finished_at: str | None


class PayoutsOverLimit(BaseModel):
    """The queue's claims paid more than the approval limit they were decided under,
    and how many of those payments carry a handler's sign-off."""

    paid: int
    signed_off: int


class FinishIn(BaseModel):
    status: Literal["finished", "stopped"]
    # Why, if it stopped.
    reason: str | None


class DispatchClaim(BaseModel):
    """A claim in a dispatch, where it stands, and what it took in that dispatch."""

    claim_id: str
    summary: str
    status: Status
    decision: DecisionKind | None
    payout: float | None
    cost: float
    seconds: float


class HeldPayout(BaseModel):
    claim_id: str
    payout: float


class DispatchSummary(BaseModel):
    approved: int
    declined: int
    referred: int
    held: list[HeldPayout]
    sent_back: list[str]
    left_for_handler: list[str]
    in_progress: list[str]
    waiting: list[str]


class Dispatch(Run):
    claims: list[DispatchClaim]
    summary: DispatchSummary | None
    cost: float


Letter = Literal["F", "C", "B", "A"]


class Grade(BaseModel):
    """How well the agent explained a decision, against the handler's reason: a score
    from 0 for F to 3 for A, and how likely it gave the same grounds and section."""

    score: float
    letter: Letter
    same_grounds: float
    same_section: float


class Scores(BaseModel):
    """An evaluation's measures, from our team's labs."""

    decision_accuracy: float
    accuracy: float
    cost_of_mistakes: float
    straight_through: float
    # The average of the claims the judge graded, or None if it graded none.
    grade: float | None
    graded: int
    cost_per_claim: float
    # From start to finish, which on Supabase is mostly waiting for the database.
    seconds_per_claim: float
    # The model's calls alone, which is what a version of the agent changes.
    model_seconds_per_claim: float


class EvaluationSummary(Run):
    claim_count: int
    # Apart from the claim agent's cost.
    judge_cost: float
    # None until the evaluation has ended.
    scores: Scores | None


class EvaluationClaim(BaseModel):
    """A copy in an evaluation: the agent's decision beside the handler's."""

    claim_id: str
    copy_of: str
    summary: str
    status: Status
    decision: DecisionKind | None
    payout: float | None
    reason: str | None
    handler_decision: DecisionKind
    handler_payout: float
    # None while the agent may still decide the claim.
    right: bool | None
    mistake_cost: float | None
    # None until the evaluation has finished, and for a claim not graded.
    grade: Grade | None
    cost: float
    seconds: float


class Evaluation(EvaluationSummary):
    claims: list[EvaluationClaim]


class Averages(BaseModel):
    """The averages of a version's evaluations on one set, which our rule compares."""

    runs: int
    decision_accuracy: float
    accuracy: float
    cost_of_mistakes: float
    straight_through: float
    grade: float
    cost_per_claim: float
    seconds_per_claim: float
    model_seconds_per_claim: float


VersionState = Literal["under_test", "kept", "rolled_back", "stopped"]


class Configuration(BaseModel):
    """What a run's claim agents are built from. The agent reads this, so it holds no
    scores."""

    version: int
    instructions: str
    model: str
    reasoning_effort: str


class ClaimAgent(Configuration):
    """A version as a claim agent is built from it. Its instructions then end with the
    documents' contents, which aren't part of the version, so the improver can't change
    them."""

    contents: str


class Version(BaseModel):
    """A version of the claim agent, as the dashboard lists it."""

    version: int
    model: str
    reasoning_effort: str
    reason: str
    state: VersionState
    current: bool
    based_on: int | None
    approved_by: str | None
    created_at: str
    # The round it was proposed in, or None for our team's first version.
    round_id: int | None
    # The average of the held-out evaluations its rounds ran.
    held_out: Averages | None


class DiffLine(BaseModel):
    kind: Literal["added", "removed", "same", "gap"]
    text: str


class Setup(BaseModel):
    model: str
    reasoning_effort: str


class VersionDiff(BaseModel):
    """What a version changed from the one it was based on, if there was one."""

    version: int
    based_on: int | None
    before: Setup | None
    after: Setup
    lines: list[DiffLine]


class Recipe(BaseModel):
    version: int
    recipe: str
    reason: str
    approved_by: str | None
    created_at: str
    round_id: int | None


class RecipeDiff(BaseModel):
    version: int
    based_on: int | None
    lines: list[DiffLine]


class AllowedModel(BaseModel):
    """A model the claim agent may use, with its prices in dollars per million
    tokens."""

    model: str
    reasoning_efforts: list[str]
    input_price: float
    output_price: float


Share = Annotated[float, Field(ge=0, le=1)]
Points = Annotated[float, Field(ge=0, le=3)]
Growth = Annotated[float, Field(ge=0, le=10)]


class Settings(BaseModel):
    """What a senior handler can change. Accuracy and the grade are compared as a
    difference, cost and time as a share of the old value."""

    approval_limit: float = Field(gt=0, le=1_000_000)
    accuracy_floor: Share
    grade_floor: Points
    accuracy_noise: Share
    grade_noise: Points
    cost_noise: Share
    time_noise: Share
    accuracy_tolerance: Share
    grade_tolerance: Points
    cost_tolerance: Growth
    time_tolerance: Growth
    round_limit: float = Field(gt=0, le=100)
    agents: int = Field(ge=1, le=25)


class SettingChange(BaseModel):
    name: str
    old: float
    new: float
    changed_by: str
    changed_at: str


class SettingsView(BaseModel):
    """The settings, their latest changes and the models allowed."""

    settings: Settings
    changes: list[SettingChange]
    models: list[AllowedModel]


Stage = Literal[
    "first_evaluations",
    "improving",
    "change_waiting",
    "evaluations",
    "recipe_waiting",
    "finished",
    "stopped",
]
Text = Annotated[str, Field(min_length=1)]


class Progress(BaseModel):
    """How many of a stage's evaluations have started."""

    started: int
    planned: int


class Round(BaseModel):
    """One of the improver's rounds."""

    round_id: int
    stage: Stage
    progress: Progress | None
    recipe_version: int
    settings: Settings
    base_version: int
    # The version it tried, with the improver's reason, once a handler approved one.
    version: int | None
    tried: Setup | None
    reason: str | None
    verdict: Literal["kept", "rolled_back", "stopped"] | None
    why: str | None
    before: Averages | None
    after: Averages | None
    note: str | None
    cost: float
    started_by: str
    started_at: str
    finished_at: str | None


class Proposal(BaseModel):
    """What the improver proposed, beside what it would change."""

    proposal_id: int
    kind: Literal["change", "recipe"]
    based_on: int
    before: Setup | None
    after: Setup | None
    lines: list[DiffLine]
    reason: str
    created_at: str
    decision: Literal["approved", "rejected"] | None
    decision_reason: str | None
    decided_by: str | None
    decided_at: str | None


class RoundDetail(Round):
    proposals: list[Proposal]


class RejectIn(BaseModel):
    reason: Text


class RoundWork(BaseModel):
    """What the agent needs to work a round."""

    round_id: int
    thread_id: str
    stage: Stage
    # The evaluations the current version still needs first.
    sets: list[ClaimSet]
    agents: int
    # The recipe the round follows, and the latest version there is.
    recipe: str
    latest_recipe: int
    version: int | None
    left: float
    models: list[AllowedModel]
    improver: Setup


class ImproverCallIn(BaseModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost: float = Field(ge=0)


class Left(BaseModel):
    """What is left of a round's spending limit."""

    left: float


class ChangeIn(BaseModel):
    kind: Literal["change"]
    instructions: Text
    model: str
    reasoning_effort: str
    reason: Text


class RecipeIn(BaseModel):
    kind: Literal["recipe"]
    recipe: Text
    reason: Text


class ProposalId(BaseModel):
    proposal_id: int


class Review(BaseModel):
    """What the improver is told of a handler's review of its proposal."""

    decision: Literal["approved", "rejected"]
    reason: str | None


class ProposalDecisionIn(BaseModel):
    decision: Literal["approved", "rejected"]
    # What the improver is told, for a rejection.
    reason: str | None
    handler_id: str


class Verdict(BaseModel):
    """What became of a version, and the scores that decided it."""

    version: int
    kept: bool
    why: str
    current_version: int
    held_out_before: Averages | None
    held_out_after: Averages | None
    evaluation_after: Averages | None
    left: float


class EvaluationPlan(BaseModel):
    """The evaluations a new version needs, or its verdict if they don't fit."""

    sets: list[ClaimSet]
    verdict: Verdict | None


class FinishRoundIn(BaseModel):
    stage: Literal["finished", "stopped"]
    note: str | None


CopilotKind = Literal["claims", "customers", "context", "work", "memory", "action"]
TurnState = Literal["working", "waiting", "done", "failed", "stopped"]


class MessageIn(BaseModel):
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]


class ConfirmationIn(BaseModel):
    """A handler's answer to a confirmation: whether to sign off and pay."""

    confirmed: bool


class Confirmation(BaseModel):
    """A payment the Copilot asks a handler to confirm, from our records."""

    claim_id: str
    customer_name: str
    amount: float
    reason: str


class PayoutChange(BaseModel):
    step: str
    was: float
    now: float


class AmendmentConfirmation(Confirmation):
    """An amended payout to confirm. The reason is the handler's."""

    was: float
    changes: list[PayoutChange]


class SettlementConfirmation(Confirmation):
    """A handler's decision on a referred claim, to confirm. A decline pays nothing."""

    decision: Literal["approve", "decline"]
    section: str
    calculation: Calculation | None


# The fuller ones first, as they have everything the last has.
ToConfirm = AmendmentConfirmation | SettlementConfirmation | Confirmation


class CopilotStepIn(BaseModel):
    """A tool the Copilot is calling: what it's about, in a few words, and everything
    it was asked."""

    tool: Text
    kind: CopilotKind
    about: str
    asked: str


class CopilotStepEnd(BaseModel):
    """How a tool call ended: what came back, or why it was refused or failed."""

    state: Literal["done", "refused", "failed"]
    result: str
    sources: list[Source]


class CopilotStep(CopilotStepIn):
    step_id: int
    state: Literal["working", "done", "refused", "failed"]
    # None while it works.
    result: str | None
    sources: list[Source]
    # How long it took, or has taken so far.
    seconds: float


class CopilotStepId(BaseModel):
    step_id: int


class TurnAnswer(BaseModel):
    """How a turn ended: the Copilot's answer, and what it took."""

    answer: Text
    model_calls: int = Field(ge=0)
    cost: float = Field(ge=0)


class TurnError(BaseModel):
    error: Text


class Turn(BaseModel):
    turn_id: int
    message: str
    state: TurnState
    steps: list[CopilotStep]
    # Only while the turn waits for the handler's answer.
    confirmation: ToConfirm | None
    answer: str | None
    error: str | None
    model_calls: int
    cost: float
    # How long the Copilot has worked on it, without any wait for the handler.
    seconds: float


class TurnWork(BaseModel):
    """What the Copilot needs to work a turn."""

    message: str
    # What the handler answered, if the turn carries on after a confirmation.
    confirmed: bool | None
    setup: Setup


class ConversationSummary(BaseModel):
    conversation_id: str
    title: str
    created_at: str


class Conversation(ConversationSummary):
    turns: list[Turn]
