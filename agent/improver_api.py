"""The improver's client for the backend: one function for each operation a round uses.
It is apart from `agent/api.py`, so that the claim agent has no way to the scores or to
our handlers' decisions."""

from typing import Any, Literal

from agent.api import call


def create_round(handler_id: str) -> dict[str, Any]:
    return call("POST", "/runs/rounds", {"handler_id": handler_id})


def start_improving(round_id: int) -> dict[str, Any]:
    return call("POST", f"/runs/rounds/{round_id}/improving")


def get_improver_view(round_id: int) -> dict[str, Any]:
    return call("GET", f"/runs/rounds/{round_id}/view")


def record_improver_call(round_id: int, usage: dict[str, Any]) -> float:
    """Record what a call to the improver's model cost, and return what is left."""
    body = {
        "input_tokens": usage.get("prompt_tokens", 0),
        "output_tokens": usage.get("completion_tokens", 0),
        "cost": usage.get("cost") or 0,
    }
    return call("POST", f"/runs/rounds/{round_id}/calls", body)["left"]


def record_proposal(round_id: int, proposal: dict[str, Any]) -> int:
    path = f"/runs/rounds/{round_id}/proposals"
    return call("POST", path, proposal)["proposal_id"]


def record_proposal_decision(
    proposal_id: int, decision: dict[str, Any]
) -> dict[str, Any]:
    return call("POST", f"/runs/proposals/{proposal_id}/decision", decision)


def check_evaluations(round_id: int) -> dict[str, Any]:
    return call("POST", f"/runs/rounds/{round_id}/evaluations")


def settle_round(round_id: int) -> dict[str, Any]:
    return call("POST", f"/runs/rounds/{round_id}/settle")


def finish_round(
    round_id: int, stage: Literal["finished", "stopped"], note: str | None
) -> None:
    body = {"stage": stage, "note": note}
    call("POST", f"/runs/rounds/{round_id}/finish", body)
