"""The handlers' conversations with the Copilot: one turn at a time, each with its steps
and, before a payment, the confirmation it waits for. A conversation is its handler's
alone: to anyone else it isn't there."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import Connection, RowMapping, insert, select, update

from backend import configuration, db
from backend.models import (
    Confirmation,
    Conversation,
    ConversationSummary,
    CopilotStep,
    CopilotStepEnd,
    CopilotStepIn,
    Turn,
    TurnAnswer,
    TurnState,
    TurnWork,
)
from backend.requests import conflict, gone, not_found

# How long a turn may work, in seconds, before it counts as stopped.
LONGEST = 20 * 60
TITLE = 100
CUT_OFF = "The turn ended before this did."

conversations = db.copilot_conversations.c
turns = db.copilot_turns.c
steps = db.copilot_steps.c


def seconds_since(then: str) -> float:
    return (datetime.now(UTC) - datetime.fromisoformat(then)).total_seconds()


def still_working() -> Any:
    """A turn the Copilot may still write to."""
    since = datetime.now(UTC) - timedelta(seconds=LONGEST)
    limit = since.isoformat(timespec="milliseconds")
    return (turns.state == "working") & (turns.working_since >= limit)


def state_of(turn: RowMapping) -> TurnState:
    if turn["state"] == "working" and seconds_since(turn["working_since"]) > LONGEST:
        return "stopped"
    return turn["state"]


def listed(database: Connection, handler_id: str) -> list[ConversationSummary]:
    rows = database.execute(
        select(db.copilot_conversations)
        .where(conversations.handler_id == handler_id)
        .order_by(conversations.created_at.desc())
    ).mappings()
    return [ConversationSummary.model_validate(dict(row)) for row in rows]


def step_of(row: RowMapping, turn: TurnState) -> CopilotStep:
    """A step as the sidebar shows it. One left working by a turn that ended failed."""
    shown = {
        **row,
        "tool": row["tool"],
        "state": row["step_state"],
        "seconds": row["step_seconds"],
    }
    if row["step_state"] == "working":
        shown["seconds"] = seconds_since(row["started_at"])
        if turn in {"failed", "stopped"}:
            shown.update(state="failed", result=CUT_OFF, seconds=0)
    return CopilotStep.model_validate(shown)


def turn_of(rows: list[RowMapping]) -> Turn:
    """A turn from its rows, one for each step."""
    turn = rows[0]
    state = state_of(turn)
    worked = turn["worked"]
    if state == "working":
        worked += seconds_since(turn["working_since"])
    if state == "stopped":
        worked += LONGEST
    return Turn.model_validate(
        {
            **turn,
            "state": state,
            "steps": [step_of(row, state) for row in rows if row["step_id"]],
            "confirmation": turn["confirmation"] if state == "waiting" else None,
            "seconds": worked,
        }
    )


def read(database: Connection, handler_id: str, conversation_id: str) -> Conversation:
    """Read a conversation in one query, as the sidebar asks for it every second."""
    c, t, s = db.copilot_conversations, db.copilot_turns, db.copilot_steps
    renamed = {"state": "step_state", "seconds": "step_seconds"}
    of_step = [
        column.label(renamed.get(column.name, column.name))
        for column in s.c
        if column.name != "turn_id"
    ]
    rows = (
        database.execute(
            select(c, *(col for col in t.c if col.name != "conversation_id"), *of_step)
            .select_from(
                c.join(t, t.c.conversation_id == c.c.conversation_id).outerjoin(
                    s, s.c.turn_id == t.c.turn_id
                )
            )
            .where(c.c.conversation_id == conversation_id, c.c.handler_id == handler_id)
            .order_by(t.c.turn_id, s.c.step_id)
        )
        .mappings()
        .all()
    )
    if not rows:
        raise not_found(f"Conversation {conversation_id}")
    of_turn: dict[int, list[RowMapping]] = {}
    for row in rows:
        of_turn.setdefault(row["turn_id"], []).append(row)
    return Conversation.model_validate(
        {**rows[0], "turns": [turn_of(each) for each in of_turn.values()]}
    )


def add_turn(database: Connection, conversation_id: str, message: str) -> int:
    return database.execute(
        insert(db.copilot_turns)
        .values(
            conversation_id=conversation_id,
            message=message,
            state="working",
            working_since=db.precise_now(),
            worked=0,
            model_calls=0,
            cost=0,
        )
        .returning(turns.turn_id)
    ).scalar_one()


def start(database: Connection, handler_id: str, message: str) -> tuple[str, int]:
    """Start a conversation with its first message. Return it and its turn."""
    # Long enough for a Runtime session's id.
    conversation_id = f"copilot-{uuid4()}"
    now = db.precise_now()
    database.execute(
        insert(db.copilot_conversations).values(
            conversation_id=conversation_id,
            handler_id=handler_id,
            title=message[:TITLE],
            created_at=now,
            touched_at=now,
        )
    )
    return conversation_id, add_turn(database, conversation_id, message)


def send(
    database: Connection, handler_id: str, conversation_id: str, message: str
) -> int:
    """Start the next turn, unless one is still going. Return its id."""
    # First, as it locks the row: of two messages at once, the second sees the first.
    found = database.execute(
        update(db.copilot_conversations)
        .where(
            conversations.conversation_id == conversation_id,
            conversations.handler_id == handler_id,
        )
        .values(touched_at=db.precise_now())
    ).rowcount
    if not found:
        raise not_found(f"Conversation {conversation_id}")
    latest = (
        database.execute(
            select(db.copilot_turns)
            .where(turns.conversation_id == conversation_id)
            .order_by(turns.turn_id.desc())
            .limit(1)
        )
        .mappings()
        .one()
    )
    state = state_of(latest)
    if state == "waiting":
        raise conflict("Answer the confirmation first.")
    if state == "working":
        raise conflict("The Copilot is still working on your last message.")
    return add_turn(database, conversation_id, message)


def turn_row(
    database: Connection, handler_id: str, conversation_id: str, turn_id: int
) -> RowMapping:
    row = database.execute(
        select(db.copilot_turns)
        .join(db.copilot_conversations)
        .where(
            turns.turn_id == turn_id,
            turns.conversation_id == conversation_id,
            conversations.handler_id == handler_id,
        )
    )
    found = row.mappings().first()
    if found is None:
        raise not_found(f"Turn {turn_id} of conversation {conversation_id}")
    return found


def answer(
    database: Connection,
    handler_id: str,
    conversation_id: str,
    turn_id: int,
    confirmed: bool,
) -> None:
    """Record a handler's answer to a confirmation, once, so the turn carries on."""
    turn_row(database, handler_id, conversation_id, turn_id)
    moved = database.execute(
        update(db.copilot_turns)
        .where(turns.turn_id == turn_id, turns.state == "waiting")
        .values(state="working", working_since=db.precise_now(), confirmed=confirmed)
    ).rowcount
    if not moved:
        raise conflict("That isn't waiting for an answer any more.")


def not_working(turn_id: int) -> Exception:
    return gone(f"Turn {turn_id} has ended")


def working_turn(
    database: Connection, handler_id: str, conversation_id: str, turn_id: int
) -> RowMapping:
    """A turn the Copilot is working, or a refusal that tells it to stop."""
    turn = turn_row(database, handler_id, conversation_id, turn_id)
    if state_of(turn) != "working":
        raise not_working(turn_id)
    return turn


def work(turn: RowMapping) -> TurnWork:
    return TurnWork(
        message=turn["message"],
        confirmed=turn["confirmed"],
        setup=configuration.copilot_setup(),
    )


def move(database: Connection, turn: RowMapping, state: TurnState, **more: Any) -> None:
    """Move a working turn on, unless it has ended since it was read."""
    worked = turn["worked"] + seconds_since(turn["working_since"])
    moved = database.execute(
        update(db.copilot_turns)
        .where(turns.turn_id == turn["turn_id"], still_working())
        .values(state=state, worked=worked, **more)
    ).rowcount
    if not moved:
        raise not_working(turn["turn_id"])


def pause(database: Connection, turn: RowMapping, asked: Confirmation) -> None:
    move(database, turn, "waiting", confirmation=asked.model_dump(), confirmed=None)


def finish(database: Connection, turn: RowMapping, ended: TurnAnswer) -> None:
    move(database, turn, "done", **ended.model_dump())


def fail(database: Connection, turn: RowMapping, error: str) -> None:
    move(database, turn, "failed", error=error)


def not_taken(
    database: Connection, handler_id: str, conversation_id: str, turn_id: int, why: str
) -> None:
    """Fail a turn the Copilot didn't take, unless it has ended in the meantime."""
    turn = turn_row(database, handler_id, conversation_id, turn_id)
    if state_of(turn) == "working":
        fail(database, turn, why)


def add_step(database: Connection, turn: RowMapping, step: CopilotStepIn) -> int:
    return database.execute(
        insert(db.copilot_steps)
        .values(
            turn_id=turn["turn_id"],
            state="working",
            sources=[],
            started_at=db.precise_now(),
            **step.model_dump(),
        )
        .returning(steps.step_id)
    ).scalar_one()


def end_step(
    database: Connection, turn: RowMapping, step_id: int, ended: CopilotStepEnd
) -> None:
    which = (steps.step_id == step_id) & (steps.turn_id == turn["turn_id"])
    started = database.execute(select(steps.started_at).where(which)).scalar()
    if started is None:
        raise not_found(f"Step {step_id}")
    database.execute(
        update(db.copilot_steps)
        .where(which)
        .values(seconds=seconds_since(started), **ended.model_dump())
    )
