"""The improver's client for the backend: one function for each operation a round uses.
It is apart from `agent/api.py`, so that the claim agent has no way to the scores or to
our handlers' decisions."""

from typing import Any, Literal

from agent.api import call


def get_round_work(round_id: int) -> dict[str, Any]:
    return call("GET", f"/runs/rounds/{round_id}")


def get_review(round_id: int, proposal_id: int) -> dict[str, Any]:
    return call("GET", f"/runs/rounds/{round_id}/proposals/{proposal_id}")


def round_heard(round_id: int) -> None:
    call("POST", f"/runs/rounds/{round_id}/heard")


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


def check_evaluations(round_id: int) -> dict[str, Any]:
    return call("POST", f"/runs/rounds/{round_id}/evaluations")


def settle_round(round_id: int) -> dict[str, Any]:
    return call("POST", f"/runs/rounds/{round_id}/settle")


def finish_round(
    round_id: int, stage: Literal["finished", "stopped"], note: str | None
) -> None:
    body = {"stage": stage, "note": note}
    call("POST", f"/runs/rounds/{round_id}/finish", body)
