"""The improver's rounds: where each has got to, what it may still spend, what the
improver sees, and what becomes of its proposals. A round keeps the settings it
started with. Once it is closed, everything it still tries to do is refused."""

import json
from collections.abc import Collection
from dataclasses import dataclass, replace
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    ColumnElement,
    Connection,
    RowMapping,
    delete,
    func,
    insert,
    select,
    update,
)

from backend import configuration, db, runs, scoring, settings
from backend.configuration import allowed_models, name_of
from backend.models import (
    Averages,
    ChangeIn,
    ClaimSet,
    Configuration,
    EvaluationPlan,
    Progress,
    Proposal,
    ProposalDecisionIn,
    RecipeIn,
    Review,
    Round,
    RoundDetail,
    RoundWork,
    Settings,
    Setup,
    Stage,
    Verdict,
)
from backend.records import Records
from backend.requests import conflict, gone, not_found
from backend.verdict import keep_or_roll_back

CLOSED: tuple[Stage, ...] = ("finished", "stopped")
WAITING: tuple[Stage, ...] = ("change_waiting", "recipe_waiting")
WORKING: tuple[Stage, ...] = ("first_evaluations", "improving", "evaluations")
# What each new version is evaluated on. Held-out scores move from one run to the next,
# so the rule compares the average of two.
EVALUATIONS: tuple[ClaimSet, ...] = ("evaluation", "held_out", "held_out")
WEAKEST = 5
RULE = (
    "A new version is kept when it reaches the objectives on the held-out set, at "
    "least one measure improves by more than its noise and none gets worse by more "
    "than its tolerance. Accuracy and the grade are compared as a difference, cost "
    "and the model's time as a share of the old value."
)


def cost_of(round_id: Any) -> ColumnElement[float]:
    """What a round has spent: the improver's calls, its evaluations and the judge."""
    calls, r, mc = db.improver_calls, db.runs, db.model_calls

    def total(column: Any, joined: Any, which: Any) -> Any:
        amount = select(func.coalesce(func.sum(column), 0.0))
        return amount.select_from(joined).where(which == round_id).scalar_subquery()

    return (
        total(calls.c.cost, calls, calls.c.round_id)
        + total(mc.c.cost, mc.join(r, r.c.run_id == mc.c.run_id), r.c.round_id)
        + total(r.c.judge_cost, r, r.c.round_id)
    )


def find(database: Connection, round_id: int) -> tuple[RowMapping, float]:
    """A round's row, and what it has spent."""
    r = db.rounds
    row = (
        database.execute(
            select(r, cost_of(r.c.round_id).label("cost")).where(
                r.c.round_id == round_id
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise not_found(f"Round {round_id}")
    return row, row["cost"]


def rule_of(row: RowMapping) -> Settings:
    return Settings.model_validate_json(row["settings"])


def left_of(row: RowMapping) -> float:
    return round(rule_of(row).round_limit - row["cost"], 6)


def open_round(database: Connection, round_id: int) -> RowMapping:
    row, _ = find(database, round_id)
    if row["stage"] in CLOSED:
        raise gone(f"Round {round_id} is {row['stage']}")
    return row


def move(
    database: Connection,
    round_id: int,
    stage: Stage,
    among: Collection[Stage],
    **values: Any,
) -> None:
    """Move a round on, unless a handler stopped it in the meantime."""
    r = db.rounds.c
    moved = database.execute(
        update(db.rounds)
        .where(r.round_id == round_id, r.stage.in_(among))
        .values(stage=stage, **values)
    ).rowcount
    if not moved:
        raise gone(f"Round {round_id} has moved on")


def missing(scores: dict[ClaimSet, list[Averages]]) -> list[ClaimSet]:
    """The evaluations a version still needs before it can be compared."""
    wanted = list(EVALUATIONS)
    for claim_set, counted in scores.items():
        for _ in counted[: wanted.count(claim_set)]:
            wanted.remove(claim_set)
    return wanted


def scores_by_set(database: Connection, version: int) -> dict[ClaimSet, list[Averages]]:
    """Each evaluation that counts towards a version's scores, by its set."""
    found: dict[ClaimSet, list[Averages]] = {"evaluation": [], "held_out": []}
    for run in runs.counted(database, db.runs.c.version == version):
        found[run.claim_set].append(run.averages)
    return found


def close(
    database: Connection,
    row: RowMapping,
    stage: Stage,
    note: str | None,
    among: Collection[Stage] = WORKING,
) -> None:
    """End a round, and any evaluation still running in it. A version it hadn't judged
    yet never becomes the current one, and a verdict already given stands."""
    values: dict[str, Any] = {"note": note, "finished_at": db.precise_now()}
    unjudged = row["version"] is not None and row["verdict"] is None
    if unjudged:
        state = "rolled_back" if stage == "finished" else "stopped"
        why = "It was never evaluated." if stage == "finished" else None
        values |= {"verdict": state, "why": why}
        set_state(database, row["version"], state)
    move(database, row["round_id"], stage, among, **values)
    runs.end(database, db.runs.c.round_id == row["round_id"], "stopped", note)


def set_state(database: Connection, version: int, state: str) -> None:
    c = db.configurations
    database.execute(update(c).where(c.c.version == version).values(state=state))


def working(database: Connection, *which: Any) -> list[RowMapping]:
    """The rounds the improver is working on, held until we are done with them."""
    r = db.rounds
    query = select(r).where(r.c.stage.in_(WORKING), *which).with_for_update()
    return list(database.execute(query).mappings())


def stop_quiet(database: Connection, reason: str) -> None:
    """Close the rounds the agent has stopped speaking of. One waiting for a handler
    carries on, as its progress is saved."""
    for row in working(database, db.rounds.c.heard_at < db.quiet_since()):
        close(database, row, "stopped", reason)


def heard(database: Connection, round_id: int) -> None:
    """Note that the improver is still working on a round, or tell it that it isn't."""
    r = db.rounds.c
    noted = database.execute(
        update(db.rounds)
        .where(r.round_id == round_id, r.stage.in_(WORKING))
        .values(heard_at=db.precise_now())
    ).rowcount
    if not noted:
        raise gone(f"Round {round_id} isn't being worked")


def to_work(database: Connection, known: Records, round_id: int) -> RoundWork:
    """A round for the agent to work, with the evaluations it needs first."""
    row = open_round(database, round_id)
    if row["stage"] in WAITING:
        raise conflict(f"Round {round_id} is waiting for a handler")
    first = row["stage"] == "first_evaluations"
    sets = missing(scores_by_set(database, row["base_version"])) if first else []
    return work_of(database, known, round_id, sets)


def work_of(
    database: Connection, known: Records, round_id: int, sets: list[ClaimSet]
) -> RoundWork:
    """What the agent needs to work a round."""
    row, _ = find(database, round_id)
    texts = db.recipes
    latest = database.execute(select(func.max(texts.c.version))).scalar_one()
    recipe = database.execute(
        select(texts.c.recipe).where(texts.c.version == row["recipe_version"])
    ).scalar_one()
    return RoundWork(
        round_id=round_id,
        thread_id=f"round-{round_id}-{row['token']}",
        stage=row["stage"],
        sets=sets,
        agents=rule_of(row).agents,
        recipe=recipe,
        latest_recipe=latest,
        version=row["version"],
        left=left_of(row),
        models=allowed_models(known),
        improver=configuration.improver_setup(),
    )


def create(database: Connection, handler_id: str) -> int:
    """Open a round, unless one waits for a handler, and return its id."""
    r = db.rounds
    waiting = database.execute(
        select(r.c.round_id).where(r.c.stage.in_(WAITING))
    ).scalar()
    if waiting:
        raise conflict(f"Round {waiting} is waiting for a handler. Finish it first.")
    current = configuration.current(database).version
    sets = missing(scores_by_set(database, current))
    recipe = select(func.max(db.recipes.c.version)).scalar_subquery()
    now = db.precise_now()
    return database.execute(
        insert(r)
        .values(
            token=uuid4().hex[:6],
            stage="first_evaluations" if sets else "improving",
            recipe_version=recipe,
            settings=settings.read(database).model_dump_json(),
            base_version=current,
            planned=len(sets),
            started_by=handler_id,
            started_at=now,
            heard_at=now,
        )
        .returning(r.c.round_id)
    ).scalar_one()


def cancel(database: Connection, round_id: int, reason: str) -> None:
    """Stop a new round the agent didn't take, unless a handler already has."""
    for row in working(database, db.rounds.c.round_id == round_id):
        close(database, row, "stopped", reason)


def start_improving(database: Connection, known: Records, round_id: int) -> RoundWork:
    """Move on from the first evaluations, or stop the round if the current version
    still has no scores to compare with."""
    row = open_round(database, round_id)
    if missing(scores_by_set(database, row["base_version"])):
        cut = database.execute(
            select(func.count())
            .select_from(db.runs)
            .where(db.runs.c.round_id == round_id, db.runs.c.status == "finished")
        ).scalar_one()
        note = (
            "The judge couldn't grade the current version's evaluations, so there is "
            "nothing to compare a change with."
            if cut == row["planned"]
            else "The first evaluations were cut short, so there is nothing to compare "
            "a change with."
        )
        close(database, row, "stopped", note)
    else:
        move(database, round_id, "improving", ("first_evaluations",))
    return work_of(database, known, round_id, [])


def cost_per_claim(database: Connection, known: Records, model: str) -> float | None:
    """The highest cost of any claim so far on a model. For a model with no runs yet,
    the current model's, scaled by the larger ratio of their prices."""
    calls, r = runs.totals(db.model_calls, cost="cost"), db.runs
    rows = database.execute(
        select(r.c.model, func.max(calls.c.cost).label("cost"))
        .join(calls, calls.c.run_id == r.c.run_id)
        .group_by(r.c.model)
    )
    highest = {row.model: row.cost for row in rows}
    if model in highest:
        return highest[model]
    current = configuration.current(database).model
    prices = {m.model: m for m in allowed_models(known)}
    if current not in highest or current not in prices or model not in prices:
        return None
    new, old = prices[model], prices[current]
    return highest[current] * max(
        new.input_price / old.input_price, new.output_price / old.output_price
    )


def estimate(
    database: Connection, known: Records, model: str, sets: Collection[ClaimSet]
) -> float:
    """What evaluations on a model are likely to cost at most. Before any claim has
    been worked there is nothing to go on, so 0."""
    h = db.handler_decisions
    sizes = database.execute(
        select(h.c.claim_set, func.count().label("size")).group_by(h.c.claim_set)
    )
    size = {row.claim_set: row.size for row in sizes}
    each = cost_per_claim(database, known, model) or 0
    return each * sum(size[claim_set] for claim_set in sets)


def config_for(
    database: Connection, known: Records, round_id: int, claim_set: ClaimSet
) -> Configuration:
    """The version a round's next evaluation is on, if the round can still pay for it:
    the one under test, or the current one before there is any."""
    row = open_round(database, round_id)
    used = configuration.version(database, row["version"] or row["base_version"])
    if used is None:
        raise not_found(f"Round {round_id}'s version")
    if estimate(database, known, used.model, [claim_set]) > left_of(row):
        raise gone(f"Round {round_id} can't afford another evaluation")
    return used


def check_claim(database: Connection, round_id: int) -> None:
    """Refuse a round's next claim once the round is closed or has spent its limit."""
    if left_of(open_round(database, round_id)) <= 0:
        raise gone(f"Round {round_id} has spent its limit")


def propose(
    database: Connection, known: Records, round_id: int, body: ChangeIn | RecipeIn
) -> int:
    """Record a proposal, for a handler to approve or reject."""
    p = db.proposals
    if isinstance(body, ChangeIn):
        check_model(known, body.model, body.reasoning_effort)
        values = {
            "text": body.instructions,
            "model": body.model,
            "reasoning_effort": body.reasoning_effort,
        }
    else:
        values = {"text": body.recipe}
    stage: Stage = "change_waiting" if body.kind == "change" else "recipe_waiting"
    move(database, round_id, stage, ("improving",))
    return database.execute(
        insert(p)
        .values(
            round_id=round_id,
            kind=body.kind,
            reason=body.reason,
            created_at=db.now(),
            **values,
        )
        .returning(p.c.proposal_id)
    ).scalar_one()


def check_model(known: Records, model: str, effort: str) -> None:
    allowed = {m.model: m.reasoning_efforts for m in allowed_models(known)}
    if effort not in allowed.get(model, []):
        raise conflict(f"{model} at {effort} isn't one of the models allowed")


@dataclass(frozen=True)
class Reviewed:
    """A proposal a handler has just reviewed, with the version or the recipe that an
    approval saved."""

    proposal_id: int
    round_id: int
    waited: Stage
    version: int | None = None
    recipe: int | None = None


def decide(
    database: Connection, known: Records, proposal_id: int, body: ProposalDecisionIn
) -> Reviewed:
    """Record a handler's decision on the proposal a round is waiting on. An approval
    saves the new version or recipe."""
    p = db.proposals
    row = (
        database.execute(select(p).where(p.c.proposal_id == proposal_id))
        .mappings()
        .first()
    )
    if row is None:
        raise not_found(f"Proposal {proposal_id}")
    round_id = row["round_id"]
    current, _ = find(database, round_id)
    if row["decision"] or current["stage"] not in WAITING:
        raise conflict("This proposal isn't waiting for a decision any more")
    reviewed = Reviewed(proposal_id, round_id, current["stage"])
    values: dict[str, Any] = {"heard_at": db.precise_now()}
    if body.decision == "approved":
        saved = {
            "reason": row["reason"],
            "approved_by": body.handler_id,
            "created_at": db.now(),
            "round_id": round_id,
        }
        if row["kind"] == "recipe":
            t = db.recipes
            recipe = database.execute(
                insert(t).values(recipe=row["text"], **saved).returning(t.c.version)
            ).scalar_one()
            reviewed = replace(reviewed, recipe=recipe)
        else:
            check_model(known, row["model"], row["reasoning_effort"])
            c = db.configurations
            version = database.execute(
                insert(c)
                .values(
                    instructions=row["text"],
                    model=row["model"],
                    reasoning_effort=row["reasoning_effort"],
                    state="under_test",
                    based_on=current["base_version"],
                    **saved,
                )
                .returning(c.c.version)
            ).scalar_one()
            values["version"] = version
            reviewed = replace(reviewed, version=version)
    move(database, round_id, "improving", WAITING, **values)
    database.execute(
        update(p)
        .where(p.c.proposal_id == proposal_id)
        .values(
            decision=body.decision,
            decision_reason=body.reason,
            decided_by=body.handler_id,
            decided_at=db.now(),
        )
    )
    return reviewed


def clear_review(database: Connection, reviewed: Reviewed) -> None:
    """Undo a review the agent wasn't given, with the version or the recipe it saved,
    which nothing has used yet. If a handler has stopped the round since, it stands."""
    r, p = db.rounds.c, db.proposals.c
    # A recipe is reviewed after a version, which the round keeps.
    version = {"version": None} if reviewed.version is not None else {}
    waiting = database.execute(
        update(db.rounds)
        .where(r.round_id == reviewed.round_id, r.stage == "improving")
        .values(stage=reviewed.waited, **version)
    ).rowcount
    if not waiting:
        return
    undecided = dict.fromkeys(
        ("decision", "decision_reason", "decided_by", "decided_at")
    )
    database.execute(
        update(db.proposals)
        .where(p.proposal_id == reviewed.proposal_id)
        .values(undecided)
    )
    for table, saved in (
        (db.configurations, reviewed.version),
        (db.recipes, reviewed.recipe),
    ):
        if saved is not None:
            database.execute(delete(table).where(table.c.version == saved))


def review(database: Connection, round_id: int, proposal_id: int) -> Review:
    """What a handler decided on a round's proposal, for the improver."""
    p = db.proposals.c
    row = database.execute(
        select(p.decision, p.decision_reason).where(
            p.proposal_id == proposal_id, p.round_id == round_id
        )
    ).first()
    if row is None:
        raise not_found(f"Round {round_id}'s proposal {proposal_id}")
    if row.decision is None:
        raise conflict(f"Proposal {proposal_id} is waiting for a handler")
    return Review(decision=row.decision, reason=row.decision_reason)


def record_call(database: Connection, round_id: int, usage: dict[str, Any]) -> float:
    """Record a call the improver made, and return what is left of the limit."""
    row = open_round(database, round_id)
    database.execute(
        insert(db.improver_calls).values(
            round_id=round_id, created_at=db.now(), **usage
        )
    )
    return round(left_of(row) - usage["cost"], 6)


def plan_evaluations(
    database: Connection, known: Records, round_id: int
) -> EvaluationPlan:
    """Start the new version's evaluations, or roll it back if the round can't pay
    for them all."""
    row = open_round(database, round_id)
    if row["version"] is None or row["verdict"] or row["stage"] != "improving":
        raise conflict("There's no new version to evaluate. Propose a change first.")
    used = configuration.version(database, row["version"])
    if used is None:
        raise not_found(f"Version {row['version']}")
    cost, left = estimate(database, known, used.model, EVALUATIONS), left_of(row)
    if cost > left:
        why = (
            f"Its evaluations could cost about ${cost:.2f}, and ${max(left, 0):.2f} of "
            "the round's limit was left."
        )
        verdict = save_verdict(database, row, (False, why), (None, None))
        return EvaluationPlan(sets=[], verdict=verdict)
    move(database, round_id, "evaluations", ("improving",), planned=len(EVALUATIONS))
    return EvaluationPlan(sets=list(EVALUATIONS), verdict=None)


def settle(database: Connection, round_id: int) -> Verdict:
    """Keep the version under test or roll it back, by our rule."""
    row = open_round(database, round_id)
    if row["stage"] != "evaluations":
        raise conflict(f"Round {round_id} has no evaluations to settle")
    before = scoring.average(scores_by_set(database, row["base_version"])["held_out"])
    scores = scores_by_set(database, row["version"])
    after = scoring.average(scores["held_out"])
    finished = database.execute(
        select(func.count())
        .select_from(db.runs)
        .where(
            db.runs.c.round_id == round_id,
            db.runs.c.version == row["version"],
            db.runs.c.status == "finished",
        )
    ).scalar_one()
    if finished < len(EVALUATIONS):
        kept, why = False, "Its evaluations were cut short."
    elif before is None or after is None or "held_out" in missing(scores):
        kept, why = False, "The judge couldn't grade its evaluations."
    else:
        kept, why = keep_or_roll_back(after, before, rule_of(row))
    return save_verdict(database, row, (kept, why), (before, after))


def save_verdict(
    database: Connection,
    row: RowMapping,
    ruling: tuple[bool, str],
    held_out: tuple[Averages | None, Averages | None],
) -> Verdict:
    """Record what became of a version and why, with the held-out scores of the current
    version and then of the new one."""
    (kept, why), (before, after) = ruling, held_out
    version = row["version"]
    state = "kept" if kept else "rolled_back"
    move(
        database,
        row["round_id"],
        "improving",
        ("improving", "evaluations"),
        verdict=state,
        why=why,
        before=before and before.model_dump_json(),
        after=after and after.model_dump_json(),
    )
    set_state(database, version, state)
    evaluated = scoring.average(scores_by_set(database, version)["evaluation"])
    return Verdict(
        version=version,
        kept=kept,
        why=why,
        current_version=version if kept else row["base_version"],
        held_out_before=before,
        held_out_after=after,
        evaluation_after=evaluated,
        left=left_of(row),
    )


def finish(database: Connection, round_id: int, stage: Stage, note: str | None) -> None:
    """End a round the improver has finished with, or that failed."""
    row = open_round(database, round_id)
    if note is None and left_of(row) <= 0:
        note = "The round spent its limit."
    if note is None and row["version"] is None:
        note = "The improver proposed no change that was approved."
    close(database, row, stage, note, (*WORKING, *WAITING))


def stop(database: Connection, round_id: int, name: str) -> None:
    """Stop an open round, for a handler."""
    row, _ = find(database, round_id)
    if row["stage"] in CLOSED:
        raise conflict(f"Round {round_id} is already {row['stage']}")
    close(database, row, "stopped", f"Stopped by {name}.", (*WORKING, *WAITING))


def beside_handler(row: RowMapping) -> dict[str, Any]:
    """The agent's answer on a claim beside the handler's, with the judge's grade."""
    judged = row["score"] is not None
    return {
        "claim_id": row["copy_of"],
        "summary": json.loads(row["body"])["summary"],
        "agent": {
            "decision": row["decision"] or "none recorded, which counts as refer",
            "payout": row["payout"],
            "reason": row["reason"],
            "section": row["section"],
        },
        "handler": {
            "decision": row["handler_decision"],
            "payout": row["handler_payout"],
            "reason": row["handler_reason"],
            "reference": row["reference"],
        },
        "judge": {
            "grade": round(row["score"], 2),
            "letter": row["letter"],
            "same_grounds": row["same_grounds"] >= scoring.LIKELY,
            "same_section": row["same_section"] >= scoring.LIKELY,
        }
        if judged
        else "not graded",
    }


def improver_view(
    database: Connection, known: Records, round_id: int
) -> dict[str, Any]:
    """What `read_results` shows the improver. From the held-out set it has the scores
    only: this is where that rule is kept."""
    row = open_round(database, round_id)
    used = configuration.current(database)
    scores = scores_by_set(database, used.version)
    evaluated = runs.latest_answers(database, used.version)
    right = [r for r in evaluated if runs.right(r)]
    weakest = sorted(
        (r for r in right if r["score"] is not None), key=lambda r: r["score"]
    )
    rule = rule_of(row)
    named = {"accuracy": "accuracy", "grade": "grade"} | {
        "cost_per_claim": "cost",
        "model_seconds_per_claim": "time",
    }

    def each(kind: str) -> dict[str, float]:
        return {m: getattr(rule, f"{s}_{kind}") for m, s in named.items()}

    def shown(claim_set: ClaimSet) -> dict[str, Any] | None:
        found = scoring.average(scores[claim_set])
        return found and found.model_dump()

    earlier = [
        r.model_dump(
            include={
                "round_id",
                "recipe_version",
                "version",
                "tried",
                "reason",
                "verdict",
                "why",
                "before",
                "after",
            }
        )
        for r in read(database, known)
        if r.verdict and r.verdict != "stopped"
    ]
    return {
        "current_version": used.model_dump(),
        "scores": {
            "evaluation_set": shown("evaluation"),
            "held_out_set": shown("held_out"),
        },
        "evaluation_set": {
            "wrong": [beside_handler(r) for r in evaluated if not runs.right(r)],
            "right_but_explained_least_well": [
                beside_handler(r) for r in weakest[:WEAKEST]
            ],
        },
        "earlier_rounds": earlier,
        "objectives_on_the_held_out_set": {
            "accuracy": rule.accuracy_floor,
            "grade": rule.grade_floor,
        },
        "noise": each("noise"),
        "tolerance": each("tolerance"),
        "rule": RULE,
        "budget_left": left_of(row),
        "models_allowed": [m.model_dump() for m in allowed_models(known)],
    }


def read(
    database: Connection, known: Records, round_id: int | None = None
) -> list[Round]:
    """The rounds, newest first, or one of them, in one query."""
    r, c, e = db.rounds, db.configurations, db.runs
    started = (
        select(func.count())
        .select_from(e)
        .where(
            e.c.round_id == r.c.round_id,
            e.c.version == func.coalesce(r.c.version, r.c.base_version),
        )
        .scalar_subquery()
    )
    query = (
        select(
            r,
            c.c.model,
            c.c.reasoning_effort,
            c.c.reason,
            cost_of(r.c.round_id).label("cost"),
            started.label("started"),
        )
        .select_from(r.outerjoin(c, c.c.version == r.c.version))
        .order_by(r.c.round_id.desc())
    )
    if round_id is not None:
        query = query.where(r.c.round_id == round_id)
    return [shown_round(row, known) for row in database.execute(query).mappings()]


def shown_round(row: RowMapping, known: Records) -> Round:
    evaluating = row["stage"] in {"first_evaluations", "evaluations"}
    tried = row["version"] is not None
    return Round.model_validate(
        {
            **row,
            "settings": rule_of(row),
            "tried": Setup.model_validate(dict(row)) if tried else None,
            "before": row["before"] and json.loads(row["before"]),
            "after": row["after"] and json.loads(row["after"]),
            "progress": Progress(started=row["started"], planned=row["planned"])
            if evaluating
            else None,
            "started_by": name_of(known, row["started_by"]),
        }
    )


def detail(database: Connection, known: Records, round_id: int) -> RoundDetail | None:
    """One round, with everything the improver proposed and what became of it."""
    found = read(database, known, round_id)
    if not found:
        return None
    shown = found[0]
    p, r, c, t = db.proposals, db.rounds, db.configurations, db.recipes
    rows = database.execute(
        select(
            p,
            c.c.instructions,
            c.c.model.label("old_model"),
            c.c.reasoning_effort.label("old_effort"),
            t.c.recipe,
        )
        .select_from(
            p.join(r, r.c.round_id == p.c.round_id)
            .join(c, c.c.version == r.c.base_version)
            .join(t, t.c.version == r.c.recipe_version)
        )
        .where(p.c.round_id == round_id)
        .order_by(p.c.proposal_id)
    ).mappings()
    return RoundDetail(
        **dict(shown), proposals=[shown_proposal(row, shown, known) for row in rows]
    )


def shown_proposal(row: RowMapping, of: Round, known: Records) -> Proposal:
    change = row["kind"] == "change"
    old = row["instructions"] if change else row["recipe"]
    return Proposal.model_validate(
        {
            **row,
            "based_on": of.base_version if change else of.recipe_version,
            "before": Setup(model=row["old_model"], reasoning_effort=row["old_effort"])
            if change
            else None,
            "after": Setup(model=row["model"], reasoning_effort=row["reasoning_effort"])
            if change
            else None,
            "lines": configuration.diff_lines(old, row["text"]),
            "decided_by": name_of(known, row["decided_by"]),
        }
    )
