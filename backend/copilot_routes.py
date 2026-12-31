"""The operations for the Copilot's conversations. A handler's sign-in opens each one,
from the dashboard and from the Copilot alike, which works as the handler who asked."""

from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Connection, RowMapping

from backend import copilot
from backend.auth import SignedIn
from backend.models import (
    Confirmation,
    ConfirmationIn,
    Conversation,
    ConversationSummary,
    CopilotStepEnd,
    CopilotStepId,
    CopilotStepIn,
    MessageIn,
    TurnAnswer,
    TurnError,
    TurnWork,
)
from backend.requests import Autocommit, Read, in_turn

router = APIRouter(prefix="/api/copilot/conversations")
TURN = "/{conversation_id}/turns/{turn_id}"


@router.get("", operation_id="list_conversations")
def list_conversations(handler: SignedIn, database: Read) -> list[ConversationSummary]:
    """List the signed-in handler's conversations, newest first."""
    return copilot.listed(database, handler.handler_id)


@router.get("/{conversation_id}", operation_id="get_conversation")
def get_conversation(
    conversation_id: str, handler: SignedIn, database: Read
) -> Conversation:
    """Get one of the handler's conversations, with its turns and their steps."""
    return copilot.read(database, handler.handler_id, conversation_id)


@router.post("", operation_id="start_conversation", status_code=HTTPStatus.ACCEPTED)
async def start_conversation(
    body: MessageIn, handler: SignedIn, request: Request
) -> Conversation:
    """Start a conversation with its first message."""
    who = handler.handler_id

    def save(database: Connection) -> Conversation:
        conversation_id, _ = copilot.start(database, who, body.message)
        return copilot.read(database, who, conversation_id)

    return await in_turn(request, save)


@router.post(
    "/{conversation_id}/turns",
    operation_id="send_message",
    status_code=HTTPStatus.ACCEPTED,
)
async def send_message(
    conversation_id: str, body: MessageIn, handler: SignedIn, request: Request
) -> Conversation:
    """Send the next message, unless the Copilot is still working on the last one."""
    who = handler.handler_id

    def save(database: Connection) -> Conversation:
        copilot.send(database, who, conversation_id, body.message)
        return copilot.read(database, who, conversation_id)

    return await in_turn(request, save)


@router.post(
    f"{TURN}/answer",
    operation_id="answer_confirmation",
    status_code=HTTPStatus.ACCEPTED,
)
async def answer_confirmation(
    conversation_id: str,
    turn_id: int,
    body: ConfirmationIn,
    handler: SignedIn,
    request: Request,
) -> Conversation:
    """Answer the confirmation a turn waits for, so that the Copilot carries on."""
    who = handler.handler_id

    def save(database: Connection) -> Conversation:
        copilot.answer(database, who, conversation_id, turn_id, body.confirmed)
        return copilot.read(database, who, conversation_id)

    return await in_turn(request, save)


def working_turn(
    conversation_id: str, turn_id: int, handler: SignedIn, database: Autocommit
) -> RowMapping:
    return copilot.working_turn(database, handler.handler_id, conversation_id, turn_id)


# What the Copilot records of its work. Each write is one statement that checks for
# itself that the turn still works, so none needs a transaction.
Working = Annotated[RowMapping, Depends(working_turn)]


@router.get(f"{TURN}/work", operation_id="get_turn_work")
def get_turn_work(turn: Working) -> TurnWork:
    """Get a turn for the Copilot to work: the message or the answer, and its model."""
    return copilot.work(turn)


@router.post(f"{TURN}/steps", operation_id="record_copilot_step")
def record_copilot_step(
    body: CopilotStepIn, turn: Working, database: Autocommit
) -> CopilotStepId:
    """Record a tool call as the Copilot makes it."""
    return CopilotStepId(step_id=copilot.add_step(database, turn, body))


@router.post(f"{TURN}/steps/{{step_id}}/end", operation_id="end_copilot_step")
def end_copilot_step(
    step_id: int, body: CopilotStepEnd, turn: Working, database: Autocommit
) -> None:
    """Record how a tool call ended."""
    copilot.end_step(database, turn, step_id, body)


@router.post(f"{TURN}/pause", operation_id="pause_turn")
def pause_turn(body: Confirmation, turn: Working, database: Autocommit) -> None:
    """Have a turn wait for the handler to confirm a payment."""
    copilot.pause(database, turn, body)


@router.post(f"{TURN}/finish", operation_id="finish_turn")
def finish_turn(body: TurnAnswer, turn: Working, database: Autocommit) -> None:
    """End a turn with the Copilot's answer."""
    copilot.finish(database, turn, body)


@router.post(f"{TURN}/fail", operation_id="fail_turn")
def fail_turn(body: TurnError, turn: Working, database: Autocommit) -> None:
    """End a turn that failed, with what went wrong."""
    copilot.fail(database, turn, body.error)
