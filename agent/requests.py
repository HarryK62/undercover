"""What the agent's two AgentCore apps share: how a payload names an operation, and
getting ready once, on the first request."""

import random
import threading
from collections.abc import Callable, Collection
from http import HTTPStatus
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.exceptions import HTTPException

from agent import identity


class Operation(BaseModel):
    """One of an app's operations, with its inputs. None is optional. An error never
    repeats an input, as one may be a handler's sign-in."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    answer: ClassVar[dict[str, bool]] = {"accepted": True}

    def run(self) -> None:
        """Take the work, or raise why it can't be taken."""
        raise NotImplementedError


class Health(Operation):
    answer = {"healthy": True}

    def run(self) -> None:
        """Nothing more: a request is only answered once the app is ready."""


def read(payload: Any, operations: dict[str, type[Operation]]) -> Operation:
    """The operation a payload asks for, or a 400 that says what is wrong with it."""
    if not isinstance(payload, dict):
        raise HTTPException(HTTPStatus.BAD_REQUEST, "The payload isn't an object")
    inputs = {**payload}
    name = inputs.pop("operation", None)
    if not isinstance(name, str) or name not in operations:
        known = ", ".join(operations)
        message = f"There is no operation {name!r}. The operations are {known}."
        raise HTTPException(HTTPStatus.BAD_REQUEST, message)
    try:
        return operations[name].model_validate(inputs)
    except ValidationError as error:
        wrong = "; ".join(f"{e['loc'][0]}: {e['msg']}" for e in error.errors())
        raise HTTPException(HTTPStatus.BAD_REQUEST, f"{name}: {wrong}") from error


def get_ready(
    ready: threading.Event,
    getting_ready: threading.Lock,
    credentials: Collection[str],
    prepare: Callable[[], None],
) -> None:
    """Get an app ready, once in its process. If it fails, the request that asked is
    answered with the error, and the next one tries again."""
    with getting_ready:
        if ready.is_set():
            return
        if identity.on_runtime():
            # Every session's snapshot has the same random numbers to come.
            random.seed()
            identity.fetch_credentials(credentials)
        prepare()
        ready.set()
