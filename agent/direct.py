"""The direct route for the claim agent's tools: the app itself, with our key."""

from typing import Any

from agent import api


def call(operation: str, arguments: dict[str, Any]) -> Any:
    """Call one operation and return its answer, or raise Refused."""
    return getattr(api, operation)(**arguments)


def shown(operation: str) -> str:
    """An operation's name, as the claim's page shows it."""
    return operation
