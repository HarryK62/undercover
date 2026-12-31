"""The UnderCover backend's API: one function for each operation the agent uses."""

import os
from http import HTTPStatus
from typing import Any, Literal, TypedDict, Unpack

import httpx

# Where the backend is, if it isn't on this machine.
URL = "UNDERCOVER_API"
# Not localhost: on Windows that tries IPv6 first and waits about two seconds a request.
BACKEND_URL = "http://127.0.0.1:8000"
# With 25 claims at once, a request may wait a while for its turn on the database.
TIMEOUT = 120
# The key that tells the backend a request is from the agent's side.
KEY = "UNDERCOVER_API_KEY"

# What the claim agent's tools and its payment use, on the Gateway too.
OPERATIONS = frozenset(
    {
        "get_claim",
        "get_policy",
        "get_claim_history",
        "calculate_payout",
        "record_decision",
        "pay_claim",
    }
)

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
]


class Source(TypedDict):
    """A file of the context layer, and where it comes from."""

    file: str
    system: str
    owner: str
    reviewed: str


class Step(TypedDict):
    kind: StepKind
    content: str
    # The files a lookup's answer came from. No other step has any.
    sources: list[Source]


class DecisionRecord(TypedDict):
    decision: DecisionKind
    payout: float
    reason: str
    section: str
    # Who or what made it, which the agent fills in and its model never sees.
    decided_by: str


class Refused(Exception):
    """A request was refused, with its status code and reason: by the backend, or by the
    Gateway in front of it."""

    def __init__(
        self,
        message: str,
        status: int = 500,
        detail: str = "",
        *,
        by_gateway: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail
        self.by_gateway = by_gateway


class Stopped(Exception):
    """The run or the improver's round has ended, or the round has spent its limit, so
    its work stops here. The claim in hand isn't at fault, and isn't tried again."""


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    url = os.environ.get(URL) or BACKEND_URL
    return httpx.Client(base_url=url, timeout=TIMEOUT)


def send(
    method: str,
    path: str,
    headers: dict[str, str],
    body: dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
) -> Any:
    """Send one request to the backend, with headers that say who it is from, and return
    its JSON, or raise Refused or Stopped."""
    with backend() as client:
        response = client.request(
            method, f"/api{path}", json=body, params=params, headers=headers
        )
    if response.is_error:
        status, detail = response.status_code, response.json()["detail"]
        if status == HTTPStatus.GONE:
            raise Stopped(detail)
        raise Refused(f"Error {status}: {detail}", status, detail)
    return response.json()


def call(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
) -> Any:
    """Send one request as the agent. The key is read each time, as a process may load
    `.env` after it imports this."""
    return send(method, path, {"X-API-Key": os.environ.get(KEY, "")}, body, params)


def get_claim(claim_id: str) -> dict[str, Any]:
    return call("GET", f"/claims/{claim_id}")


def get_policy(policy_id: str) -> dict[str, Any]:
    return call("GET", f"/policies/{policy_id}")


def get_claim_history(customer_id: str) -> dict[str, Any]:
    return call("GET", f"/customers/{customer_id}/history")


def get_current_configuration() -> dict[str, Any]:
    return call("GET", "/configuration/current")


def get_check_setup() -> dict[str, Any]:
    return call("GET", "/configuration/check")


def get_configuration(version: int) -> dict[str, Any]:
    return call("GET", f"/configuration/versions/{version}")


def start_claim(claim_id: str, run_id: int | None = None) -> dict[str, Any]:
    return call("POST", f"/claims/{claim_id}/start", {"run_id": run_id})


def take_claim(
    claim_id: str, run_id: int | None = None, *, resuming: bool
) -> dict[str, Any]:
    path = f"/claims/{claim_id}/take"
    return call("POST", path, {"run_id": run_id, "resuming": resuming})


def claim_heard(claim_id: str) -> None:
    call("POST", f"/claims/{claim_id}/heard")


def release_claim(claim_id: str, error: str) -> dict[str, Any]:
    return call("POST", f"/claims/{claim_id}/release", {"error": error})


def record_steps(claim_id: str, steps: list[Step]) -> list[dict[str, Any]]:
    return call("POST", f"/claims/{claim_id}/steps", {"steps": steps})


def record_model_call(
    claim_id: str,
    run_id: int | None,
    usage: dict[str, Any],
    seconds: float,
    steps: list[Step],
) -> list[dict[str, Any]]:
    body = {
        "run_id": run_id,
        "input_tokens": usage.get("prompt_tokens", 0),
        "output_tokens": usage.get("completion_tokens", 0),
        "cost": usage.get("cost") or 0,
        "seconds": seconds,
        "steps": steps,
    }
    return call("POST", f"/claims/{claim_id}/model-calls", body)


def record_work(
    claim_id: str, run_id: int | None, started_at: str, seconds: float
) -> dict[str, Any]:
    body = {"run_id": run_id, "started_at": started_at, "seconds": seconds}
    return call("POST", f"/claims/{claim_id}/work", body)


def record_decision(claim_id: str, **record: Unpack[DecisionRecord]) -> dict[str, Any]:
    return call("POST", f"/claims/{claim_id}/decision", {**record})


def calculate_payout(
    claim_id: str, benefit: str, lines: list[dict[str, Any]], paid_by_others: float
) -> dict[str, Any]:
    body = {"benefit": benefit, "lines": lines, "paid_by_others": paid_by_others}
    return call("POST", f"/claims/{claim_id}/payout", body)


def hold_claim(claim_id: str) -> dict[str, Any]:
    return call("POST", f"/claims/{claim_id}/hold")


def pay_claim(claim_id: str, amount: float) -> dict[str, Any]:
    return call("POST", f"/claims/{claim_id}/payment", {"amount": amount})


def create_run(round_id: int, claim_set: str, agents: int) -> dict[str, Any]:
    """Create one of a round's evaluations. The app creates every other run."""
    body = {"claim_set": claim_set, "agents": agents, "round_id": round_id}
    return call("POST", "/runs", body)


def get_run(run_id: int) -> dict[str, Any]:
    return call("GET", f"/runs/{run_id}")


def run_heard(run_id: int) -> None:
    call("POST", f"/runs/{run_id}/heard")


def list_run_claims(run_id: int) -> list[str]:
    return call("GET", f"/runs/{run_id}/claims")


def finish_run(
    run_id: int, status: Literal["finished", "stopped"], reason: str | None = None
) -> None:
    body = {"status": status, "reason": reason}
    call("POST", f"/runs/{run_id}/finish", body)
